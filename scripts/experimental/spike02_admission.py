#!/usr/bin/env python3
"""Experimental admission, idempotency and concurrent approval consumption."""

import queue
import sys
import threading
import uuid

from psycopg import sql

from spike01_batch_finalization import wait_blocked
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect


def admit(conn, approvals, executions, approval_id, request_key, fingerprint):
    approval = conn.execute(sql.SQL("SELECT consumed, slot_occupied FROM {} WHERE id = %s FOR UPDATE")
                            .format(approvals), (approval_id,)).fetchone()
    if approval is None:
        raise RuntimeError("Approval does not exist")
    existing = conn.execute(sql.SQL("SELECT id, fingerprint FROM {} WHERE request_key = %s")
                            .format(executions), (request_key,)).fetchone()
    if existing is not None:
        return ("REPLAY", existing[0]) if existing[1] == fingerprint else ("CONFLICT", None)
    if approval != (False, False):
        return ("DENIED", None)
    execution_id = uuid.uuid4().hex
    conn.execute(sql.SQL("UPDATE {} SET consumed = true, slot_occupied = true WHERE id = %s")
                 .format(approvals), (approval_id,))
    conn.execute(sql.SQL("INSERT INTO {} (id, approval_id, request_key, fingerprint) VALUES (%s, %s, %s, %s)")
                 .format(executions), (execution_id, approval_id, request_key, fingerprint))
    return ("ACCEPTED", execution_id)


def run_race(control, approvals, executions, approval_id, same_key):
    key1 = "request_" + uuid.uuid4().hex
    key2 = key1 if same_key else "request_" + uuid.uuid4().hex
    with internal_connect() as first, internal_connect() as second:
        first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
        second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
        first.execute("BEGIN")
        accepted = admit(first, approvals, executions, approval_id, key1, "same_parameters")
        expect(accepted[0], "ACCEPTED", "La première demande est admise sous verrou")
        outcome = queue.Queue()

        def compete():
            try:
                second.execute("BEGIN")
                result = admit(second, approvals, executions, approval_id, key2, "same_parameters")
                second.execute("COMMIT")
                outcome.put((True, result))
            except Exception as exc:
                outcome.put((False, type(exc).__name__))

        thread = threading.Thread(target=compete, daemon=True)
        thread.start()
        try:
            wait_blocked(control, second_pid, first_pid)
            first.execute("COMMIT")
            try:
                ok, result = outcome.get(timeout=30)
            except queue.Empty as exc:
                raise RuntimeError("Concurrent admission timed out") from exc
            if not ok:
                raise RuntimeError("Concurrent admission failed: " + result)
            expect(result, ("REPLAY", accepted[1]) if same_key else ("DENIED", None),
                   "La seconde demande reçoit la réponse attendue")
        finally:
            if first.info.transaction_status != 0:
                first.execute("ROLLBACK")
            thread.join(timeout=10)
        expect(control.execute(sql.SQL("SELECT count(*) FROM {} WHERE approval_id = %s").format(executions),
                               (approval_id,)).fetchone(), (1,), "Une seule exécution est enregistrée")
        expect(control.execute(sql.SQL("SELECT consumed, slot_occupied FROM {} WHERE id = %s").format(approvals),
                               (approval_id,)).fetchone(), (True, True),
               "Approbation et créneau sont réservés durablement")
        return key1, accepted[1]


def main():
    suffix = uuid.uuid4().hex
    approvals = sql.Identifier("spike02_approval_" + suffix)
    executions = sql.Identifier("spike02_execution_" + suffix)
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, consumed boolean NOT NULL, "
                                "slot_occupied boolean NOT NULL)").format(approvals))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, approval_id integer NOT NULL REFERENCES {}(id), "
                                    "request_key text UNIQUE NOT NULL, fingerprint text NOT NULL)")
                            .format(executions, approvals))
            try:
                control.execute(sql.SQL("INSERT INTO {} VALUES (1, false, false), (2, false, false)").format(approvals))
                print("CAS 1 — Demandes identiques concurrentes", flush=True)
                key, execution_id = run_race(control, approvals, executions, 1, same_key=True)
                print("CAS 2 — Demandes indépendantes concurrentes", flush=True)
                run_race(control, approvals, executions, 2, same_key=False)
                print("CAS 3 — Réutilisation incompatible de la clé", flush=True)
                with internal_connect() as retry:
                    retry.execute("BEGIN")
                    expect(admit(retry, approvals, executions, 1, key, "different_parameters"), ("CONFLICT", None),
                           "La clé répétée avec d'autres paramètres est refusée")
                    retry.execute("COMMIT")
                expect(control.execute(sql.SQL("SELECT id, fingerprint FROM {} WHERE request_key = %s")
                                       .format(executions), (key,)).fetchone(), (execution_id, "same_parameters"),
                       "L'exécution originale reste inchangée")
                print("Admission expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
            finally:
                control.execute(sql.SQL("DROP TABLE {}").format(executions))
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(approvals))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
