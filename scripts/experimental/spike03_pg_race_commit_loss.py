#!/usr/bin/env python3
"""Concurrent target insertion followed by loss of the worker COMMIT response."""

import secrets
import sys
import threading
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy, connect as writer_connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike03_pg_collation import target_connect
from spike03_pg_target_race import SOURCE, insert_and_classify, wait_blocked


def scenario(internal, intent, admin, observer, target, password, lock_key, mode):
    print("CAS — " + mode, flush=True)
    admin.execute(sql.SQL("TRUNCATE {}").format(target))
    internal.execute(sql.SQL("DELETE FROM {}").format(intent))
    internal.execute(sql.SQL("INSERT INTO {} (id, mode, disposition, checkpoint) VALUES (1, %s, NULL, NULL)")
                     .format(intent), (mode,))
    expect(internal.execute(sql.SQL("SELECT mode, disposition, checkpoint FROM {} WHERE id = 1").format(intent))
           .fetchone(), (mode, None, None), "Intention enregistrée avant écriture ; aucun checkpoint")
    proxy = Proxy()
    writer = None
    thread = None
    try:
        writer = writer_connect(password, proxy.port, "127.0.0.1")
        writer.execute("SET statement_timeout = '15s'")
        writer.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
        print("OK Le worker détient le verrou cible expérimental", flush=True)
        worker_pid = writer.execute("SELECT pg_backend_pid()").fetchone()[0]
        with target_connect() as actor:
            actor.execute("SET statement_timeout = '15s'")
            actor_pid = actor.execute("SELECT pg_backend_pid()").fetchone()[0]
            writer.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            expect(writer.execute(sql.SQL("SELECT count(*) FROM {} WHERE region = %s AND code = %s").format(target),
                                  SOURCE[:2]).fetchone()[0], 0, "Le worker constate d'abord la clé absente")
            actor.execute("BEGIN")
            actor_payload = "Autre-valeur" if mode == "concurrent divergent" else SOURCE[2]
            actor.execute(sql.SQL("INSERT INTO {} (region, code, payload, value_date, origin) "
                                  "VALUES (%s, %s, %s, %s, 'concurrent')").format(target),
                          (SOURCE[0], SOURCE[1], actor_payload, SOURCE[3]))
            expect(observer.execute(sql.SQL("SELECT count(*) FROM {}").format(target)).fetchone()[0], 0,
                   "La ligne concurrente non validée reste invisible")
            outcome = {}

            def attempt():
                try:
                    outcome["value"] = insert_and_classify(writer, target)
                except Exception as exc:
                    outcome["error"] = exc

            thread = threading.Thread(target=attempt, daemon=True)
            thread.start()
            try:
                wait_blocked(observer, actor_pid, worker_pid)
                actor.execute("ROLLBACK" if mode == "concurrent annulé" else "COMMIT")
                thread.join(timeout=20)
                if thread.is_alive() or "error" in outcome:
                    raise RuntimeError(f"tentative non concluante : {outcome.get('error', 'délai')}")
                expected_result = {"concurrent conforme": "PRESENT_CONFORME", "concurrent divergent": "TARGET_CONFLICT",
                                   "concurrent annulé": "INSERTED"}[mode]
                expect(outcome.get("value"), expected_result,
                       "Résultat provisoire de l'instruction conforme au sort concurrent")
            finally:
                if thread.is_alive():
                    actor.execute("ROLLBACK")
                    thread.join(timeout=20)
        proxy.intercept_commit.set()
        try:
            writer.execute("COMMIT")
        except psycopg.Error:
            print("OK Le worker ne reçoit pas la confirmation du commit", flush=True)
        else:
            raise RuntimeError("confirmation de commit inattendue")
        expect(proxy.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT cible est interceptée")
        writer.close()
        expect(internal.execute(sql.SQL("SELECT disposition, checkpoint FROM {} WHERE id = 1").format(intent))
               .fetchone(), (None, None), "Aucune disposition ni checkpoint n'a été validé")
        with writer_connect(password) as recovery:
            recovery.execute("SET statement_timeout = '15s'")
            recovery.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
            print("OK La reprise obtient le verrou avant résolution", flush=True)
            try:
                target_row = recovery.execute(sql.SQL("SELECT payload, value_date::text FROM {} "
                                                       "WHERE region = %s AND code = %s").format(target),
                                              SOURCE[:2]).fetchone()
                divergent = mode == "concurrent divergent"
                expected_payload = "Autre-valeur" if divergent else SOURCE[2]
                expect(target_row, (expected_payload, SOURCE[3]),
                       "La reprise constate la ligne divergente" if divergent else "La reprise constate une ligne présente et conforme")
                disposition = "rejet_divergence" if divergent else "present_conforme_origine_incertaine"
                updated = internal.execute(sql.SQL("UPDATE {} SET disposition = %s, checkpoint = true "
                                                   "WHERE id = 1 AND checkpoint IS NULL RETURNING disposition, checkpoint")
                                           .format(intent), (disposition,)).fetchone()
                expect(updated, (disposition, True),
                       "La résolution est enregistrée comme rejet pour divergence" if divergent
                       else "La résolution est enregistrée avec attribution incertaine")
                expect(internal.execute(sql.SQL("UPDATE {} SET disposition = %s WHERE id = 1 AND checkpoint IS NULL "
                                                "RETURNING id").format(intent), (disposition,)).fetchone(), None,
                       "Une répétition ne réapplique pas la disposition")
                expected_origin = "worker" if mode == "concurrent annulé" else "concurrent"
                actual = observer.execute(sql.SQL("SELECT region, code, payload, value_date::text, origin FROM {}")
                                          .format(target)).fetchall()
                expect(actual, [(SOURCE[0], SOURCE[1], expected_payload, SOURCE[3], expected_origin)],
                       "La ligne concurrente divergente reste inchangée sans insertion du worker" if divergent
                       else "Une seule ligne conforme reste visible sans réinsertion")
            finally:
                recovery.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
    finally:
        if writer is not None:
            writer.close()
        proxy.close()


def main():
    suffix = uuid.uuid4().hex
    target = sql.Identifier("spike03_commit_" + suffix)
    intent = sql.Identifier("spike03_commit_intent_" + suffix)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    lock_key = secrets.randbelow(2**62) + 1
    with internal_connect() as internal, target_connect() as admin, target_connect() as observer:
        internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, mode text NOT NULL, "
                                 "disposition text, checkpoint boolean)").format(intent))
        try:
            admin.execute(sql.SQL('CREATE TABLE {} (region text COLLATE "C" NOT NULL, code bigint NOT NULL, '
                                  'payload text COLLATE "C" NOT NULL, value_date date NOT NULL, origin text NOT NULL, '
                                  'PRIMARY KEY (region, code))').format(target))
            try:
                admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO synapsia_writer").format(target))
                for mode in ("concurrent conforme", "concurrent annulé", "concurrent divergent"):
                    scenario(internal, intent, admin, observer, target, password, lock_key, mode)
            finally:
                admin.execute(sql.SQL("DROP TABLE {}").format(target))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(intent))
    print("Course et commit incertain expérimentaux ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
