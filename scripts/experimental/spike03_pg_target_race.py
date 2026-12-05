#!/usr/bin/env python3
"""Controlled concurrent insertion between target lookup and attempted insert."""

import sys
import threading
import time
import uuid
from pathlib import Path

from psycopg import sql

from spike01_commit_disconnect import connect as writer_connect
from spike01_sqlalchemy import expect
from spike03_pg_collation import target_connect


SOURCE = ("K0001", 1, "Valeur-0001", "2026-01-01")


def wait_blocked(observer, blocker, blocked):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if observer.execute("SELECT %s = ANY(pg_blocking_pids(%s))", (blocker, blocked)).fetchone()[0]:
            print("OK L'insertion du worker attend la transaction concurrente", flush=True)
            return
        time.sleep(0.05)
    raise RuntimeError("attente PostgreSQL non observée")


def insert_and_classify(writer, table):
    inserted = writer.execute(sql.SQL("INSERT INTO {} (region, code, payload, value_date, origin) "
                                       "VALUES (%s, %s, %s, %s, 'worker') "
                                       "ON CONFLICT (region, code) DO NOTHING RETURNING region").format(table), SOURCE).fetchone()
    if inserted is not None:
        return "INSERTED"
    # READ COMMITTED gives this next statement a fresh snapshot after conflict.
    observed = writer.execute(sql.SQL("SELECT payload, value_date::text FROM {} WHERE region = %s AND code = %s")
                              .format(table), SOURCE[:2]).fetchone()
    if observed is None:
        raise RuntimeError("ligne concurrente non établie après conflit")
    return "PRESENT_CONFORME" if observed == SOURCE[2:] else "TARGET_CONFLICT"


def scenario(admin, observer, table, password, mode):
    print("CAS — " + mode, flush=True)
    admin.execute(sql.SQL("TRUNCATE {}").format(table))
    with writer_connect(password) as writer, target_connect() as actor:
        writer.execute("SET statement_timeout = '15s'")
        actor.execute("SET statement_timeout = '15s'")
        writer_pid = writer.execute("SELECT pg_backend_pid()").fetchone()[0]
        actor_pid = actor.execute("SELECT pg_backend_pid()").fetchone()[0]
        writer.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        expect(writer.execute(sql.SQL("SELECT count(*) FROM {} WHERE region = %s AND code = %s").format(table),
                              SOURCE[:2]).fetchone()[0], 0, "Le worker constate d'abord la clé absente")
        actor.execute("BEGIN")
        payload = "Autre-valeur" if mode == "concurrent divergent" else SOURCE[2]
        actor.execute(sql.SQL("INSERT INTO {} (region, code, payload, value_date, origin) "
                              "VALUES (%s, %s, %s, %s, 'concurrent')").format(table),
                      (SOURCE[0], SOURCE[1], payload, SOURCE[3]))
        expect(observer.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0], 0,
               "La ligne concurrente non validée est invisible")
        outcome = {}

        def attempt():
            try:
                outcome["result"] = insert_and_classify(writer, table)
                writer.execute("COMMIT")
            except Exception as exc:
                outcome["error"] = exc
                try:
                    writer.execute("ROLLBACK")
                except Exception:
                    pass

        thread = threading.Thread(target=attempt, daemon=True)
        thread.start()
        try:
            wait_blocked(observer, actor_pid, writer_pid)
            actor.execute("ROLLBACK" if mode == "concurrent annulé" else "COMMIT")
            thread.join(timeout=20)
            if thread.is_alive() or "error" in outcome:
                raise RuntimeError(f"tentative non concluante : {outcome.get('error', 'délai')}")
            expected = {"concurrent conforme": "PRESENT_CONFORME", "concurrent divergent": "TARGET_CONFLICT",
                        "concurrent annulé": "INSERTED"}[mode]
            expect(outcome.get("result"), expected, "Le résultat reflète le sort et la valeur de la ligne concurrente")
            expected_payload = "Autre-valeur" if mode == "concurrent divergent" else SOURCE[2]
            expected_origin = "worker" if mode == "concurrent annulé" else "concurrent"
            actual = observer.execute(sql.SQL("SELECT region, code, payload, value_date::text, origin FROM {}")
                                      .format(table)).fetchall()
            expect(actual, [(SOURCE[0], SOURCE[1], expected_payload, SOURCE[3], expected_origin)],
                   "Une seule ligne exacte est visible sans écrasement")
        finally:
            if thread.is_alive():
                actor.execute("ROLLBACK")
                thread.join(timeout=20)


def main():
    name = "spike03_race_" + uuid.uuid4().hex
    table = sql.Identifier(name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with target_connect() as admin, target_connect() as observer:
        admin.execute(sql.SQL('CREATE TABLE {} (region text COLLATE "C" NOT NULL, code bigint NOT NULL, '
                              'payload text COLLATE "C" NOT NULL, value_date date NOT NULL, origin text NOT NULL, '
                              'PRIMARY KEY (region, code))').format(table))
        try:
            admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO synapsia_writer").format(table))
            for mode in ("concurrent conforme", "concurrent divergent", "concurrent annulé"):
                scenario(admin, observer, table, password, mode)
        finally:
            admin.execute(sql.SQL("DROP TABLE {}").format(table))
    print("Course cible expérimentale ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
