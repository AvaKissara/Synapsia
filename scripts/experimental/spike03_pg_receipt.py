#!/usr/bin/env python3
"""Synthetic PostgreSQL artifact receipts: contention and lost COMMIT replies."""

import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike03_artifact_identity import sha
from spike03_concurrent_publish import artifact
from spike03_published_integrity import consume


DATA = artifact("rev-1")
DIGEST = sha(DATA)


def register(connection, table, revision, digest):
    inserted = connection.execute(sql.SQL("INSERT INTO {} (id, revision, digest) VALUES (1, %s, %s) "
                                          "ON CONFLICT (id) DO NOTHING RETURNING id").format(table),
                                  (revision, digest)).fetchone()
    if inserted:
        return "CREATED"
    stored = connection.execute(sql.SQL("SELECT revision, digest FROM {} WHERE id = 1").format(table)).fetchone()
    return "IDENTICAL" if stored == (revision, digest) else "CONFLICT"


def verify(control, table, path):
    row = control.execute(sql.SQL("SELECT revision, digest FROM {} WHERE id = 1").format(table)).fetchone()
    data = path.read_bytes()
    if row != ("rev-1", sha(data)):
        raise RuntimeError("reçu absent, incompatible ou empreinte différente")
    return consume(data)


def wait_blocked(observer, blocker, blocked):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if observer.execute("SELECT %s = ANY(pg_blocking_pids(%s))", (blocker, blocked)).fetchone()[0]:
            print("OK La transaction concurrente attend le premier reçu", flush=True)
            return
        time.sleep(0.05)
    raise RuntimeError("verrouillage concurrent non observé")


def concurrency(control, table, second_revision, first_commit):
    control.execute(sql.SQL("TRUNCATE {}").format(table))
    with internal_connect() as first, internal_connect() as second:
        first.execute("SET statement_timeout = '10s'")
        second.execute("SET statement_timeout = '10s'")
        first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
        second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
        first.execute("BEGIN")
        expect(register(first, table, "rev-1", DIGEST), "CREATED", "Le premier reçu est préparé")
        outcome = {}

        def contender():
            try:
                second.execute("BEGIN")
                outcome["result"] = register(second, table, second_revision, DIGEST)
                second.execute("COMMIT")
            except Exception as exc:
                outcome["error"] = exc

        thread = threading.Thread(target=contender, daemon=True)
        thread.start()
        try:
            wait_blocked(control, first_pid, second_pid)
            first.execute("COMMIT" if first_commit else "ROLLBACK")
            thread.join(timeout=15)
            if thread.is_alive() or "error" in outcome:
                raise RuntimeError(f"concurrent non concluant : {outcome.get('error', 'délai')}")
            expected = ("IDENTICAL" if second_revision == "rev-1" else "CONFLICT") if first_commit else "CREATED"
            expect(outcome.get("result"), expected, "Le second reçu respecte la décision persistée")
            expected_revision = "rev-1" if first_commit else second_revision
            row = control.execute(sql.SQL("SELECT revision, digest FROM {}").format(table)).fetchall()
            expect(row, [(expected_revision, DIGEST)], "Un seul reçu cohérent est enregistré")
        finally:
            if thread.is_alive():
                first.execute("ROLLBACK")
                thread.join(timeout=15)


def commit_loss(control, table, after_commit, path):
    control.execute(sql.SQL("TRUNCATE {}").format(table))
    password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
    proxy = Proxy(host="postgres-internal")
    client = None
    try:
        client = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                 user="synapsia_admin", password=password, sslmode="disable", connect_timeout=10,
                                 autocommit=True, cursor_factory=psycopg.ClientCursor)
        client.execute("BEGIN")
        expect(register(client, table, "rev-1", DIGEST), "CREATED", "Le reçu est préparé")
        expect(control.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0], 0,
               "Le reçu non validé est invisible")
        if after_commit:
            proxy.intercept_commit.set()
        else:
            proxy.close()
            print("OK Canal fermé avant l'envoi du commit", flush=True)
        try:
            client.execute("COMMIT")
        except psycopg.Error:
            print("OK Le producteur ne reçoit aucune confirmation", flush=True)
        else:
            raise RuntimeError("confirmation de commit inattendue")
        if after_commit:
            expect(proxy.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT est interceptée")
        client.close()
        with internal_connect() as retry:
            retry.execute("SET statement_timeout = '10s'")
            retry.execute("BEGIN")
            expect(register(retry, table, "rev-1", DIGEST), "IDENTICAL" if after_commit else "CREATED",
                   "La répétition retrouve ou crée le reçu selon la frontière de commit")
            retry.execute("COMMIT")
        expect(control.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0], 1,
               "Un seul reçu est persisté")
        expect(verify(control, table, path)["duplicate_references"], [1, 3], "Le reçu permet de vérifier l'artefact")
        path.write_bytes(b"corrupt")
        try:
            verify(control, table, path)
        except RuntimeError:
            print("OK L'artefact altéré est refusé", flush=True)
        else:
            raise RuntimeError("artefact altéré accepté")
        path.write_bytes(DATA)
    finally:
        if client is not None:
            client.close()
        proxy.close()


def main():
    table = sql.Identifier("spike03_receipt_" + uuid.uuid4().hex)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-pg-") as temporary, internal_connect() as control:
        path = Path(temporary) / "artifact.json"
        path.write_bytes(DATA)
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, revision text NOT NULL, digest text NOT NULL)").format(table))
        try:
            for name, revision, commit in (("même révision", "rev-1", True),
                                           ("révision différente", "rev-2", True),
                                           ("rollback du premier", "rev-2", False)):
                print("CAS — Concurrence : " + name, flush=True)
                concurrency(control, table, revision, commit)
            for name, after in (("coupure avant commit", False), ("réponse commit perdue", True)):
                print("CAS — " + name, flush=True)
                commit_loss(control, table, after, path)
            print("Reçus PostgreSQL expérimentaux ; SPIKE-03 reste non qualifié.", flush=True)
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(table))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
