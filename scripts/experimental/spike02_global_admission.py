#!/usr/bin/env python3
"""Synthetic global-slot admission races with durable idempotency."""

import queue
import sys
import threading
import time
import uuid

from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect


def admit(conn, approvals, slots, executions, approval_id, request_key, fingerprint):
    slot = conn.execute(sql.SQL("SELECT execution_id FROM {} WHERE id = 1 FOR UPDATE").format(slots)).fetchone()
    if slot is None:
        raise RuntimeError("Global slot missing")
    existing = conn.execute(sql.SQL("SELECT id, approval_id, fingerprint FROM {} WHERE request_key = %s")
                            .format(executions), (request_key,)).fetchone()
    if existing is not None:
        if existing[1:] != (approval_id, fingerprint):
            return ("CONFLICT", None)
        return ("REPLAY", existing[0])
    approval = conn.execute(sql.SQL("SELECT consumed FROM {} WHERE id = %s FOR UPDATE").format(approvals),
                            (approval_id,)).fetchone()
    if approval is None:
        raise RuntimeError("Approval missing")
    if slot[0] is not None or approval[0]:
        return ("DENIED", None)
    execution_id = uuid.uuid4().hex
    conn.execute(sql.SQL("INSERT INTO {} (id, approval_id, request_key, fingerprint) VALUES (%s, %s, %s, %s)")
                 .format(executions), (execution_id, approval_id, request_key, fingerprint))
    conn.execute(sql.SQL("UPDATE {} SET consumed = true WHERE id = %s").format(approvals), (approval_id,))
    conn.execute(sql.SQL("UPDATE {} SET execution_id = %s WHERE id = 1").format(slots), (execution_id,))
    return ("ACCEPTED", execution_id)


def wait_blocked(conn, blocked, blocker):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if conn.execute("SELECT %s = ANY(pg_blocking_pids(%s))", (blocker, blocked)).fetchone()[0]:
            print("OK La seconde admission attend le verrou du créneau global", flush=True)
            return
        time.sleep(0.1)
    raise RuntimeError("Concurrent admission was not observed waiting")


def reset(control, approvals, slots, executions):
    control.execute(sql.SQL("DELETE FROM {}").format(executions))
    control.execute(sql.SQL("UPDATE {} SET execution_id = NULL WHERE id = 1").format(slots))
    control.execute(sql.SQL("UPDATE {} SET consumed = false").format(approvals))


def race(control, approvals, slots, executions, roll_back_first):
    key1, key2 = uuid.uuid4().hex, uuid.uuid4().hex
    with internal_connect() as first, internal_connect() as second:
        first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
        second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
        first.execute("BEGIN")
        first_result = admit(first, approvals, slots, executions, 1, key1, "parameters_1")
        expect(first_result[0], "ACCEPTED", "La première admission prépare la réservation")
        outcome = queue.Queue()

        def compete():
            try:
                second.execute("BEGIN")
                result = admit(second, approvals, slots, executions, 2, key2, "parameters_2")
                second.execute("COMMIT")
                outcome.put((True, result))
            except Exception as exc:
                outcome.put((False, type(exc).__name__))

        thread = threading.Thread(target=compete, daemon=True)
        thread.start()
        try:
            wait_blocked(control, second_pid, first_pid)
            first.execute("ROLLBACK" if roll_back_first else "COMMIT")
            try:
                ok, second_result = outcome.get(timeout=30)
            except queue.Empty as exc:
                raise RuntimeError("Second admission timed out") from exc
            if not ok:
                raise RuntimeError("Second admission failed: " + second_result)
            if roll_back_first:
                expect(second_result[0], "ACCEPTED", "La seconde admission réussit après rollback")
                winner_id, winner_key, winner_approval, winner_params = second_result[1], key2, 2, "parameters_2"
                expected_approvals = [(1, False), (2, True)]
                expect(control.execute(sql.SQL("SELECT count(*) FROM {} WHERE request_key = %s").format(executions),
                                       (key1,)).fetchone(), (0,), "L'admission annulée n'a laissé aucune exécution")
            else:
                expect(second_result, ("DENIED", None), "La seconde admission est refusée : créneau occupé")
                winner_id, winner_key, winner_approval, winner_params = first_result[1], key1, 1, "parameters_1"
                expected_approvals = [(1, True), (2, False)]
            expect(control.execute(sql.SQL("SELECT id, consumed FROM {} ORDER BY id").format(approvals)).fetchall(),
                   expected_approvals, "Seule l'approbation gagnante est consommée")
            expect(control.execute(sql.SQL("SELECT execution_id FROM {} WHERE id = 1").format(slots)).fetchone(),
                   (winner_id,), "Le créneau global référence l'exécution gagnante")
            expect(control.execute(sql.SQL("SELECT count(*) FROM {}").format(executions)).fetchone(), (1,),
                   "Une seule exécution est persistée")
            return winner_id, winner_key, winner_approval, winner_params
        finally:
            if first.info.transaction_status != 0:
                first.execute("ROLLBACK")
            thread.join(timeout=10)


def main():
    suffix = uuid.uuid4().hex
    approvals = sql.Identifier("spike02_approval_" + suffix)
    slots = sql.Identifier("spike02_slot_" + suffix)
    executions = sql.Identifier("spike02_execution_" + suffix)
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, consumed boolean NOT NULL)").format(approvals))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, execution_id text)").format(slots))
            try:
                control.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, approval_id integer NOT NULL REFERENCES {}(id), "
                                        "request_key text UNIQUE NOT NULL, fingerprint text NOT NULL)")
                                .format(executions, approvals))
                try:
                    control.execute(sql.SQL("INSERT INTO {} VALUES (1, false), (2, false)").format(approvals))
                    control.execute(sql.SQL("INSERT INTO {} VALUES (1, NULL)").format(slots))
                    print("CAS 1 — Deux approbations et un créneau global", flush=True)
                    race(control, approvals, slots, executions, roll_back_first=False)
                    reset(control, approvals, slots, executions)
                    print("CAS 2 — Rollback de la première admission", flush=True)
                    winner_id, key, approval_id, fingerprint = race(control, approvals, slots, executions, roll_back_first=True)
                    print("CAS 3 — Répétition de la demande gagnante", flush=True)
                    with internal_connect() as retry:
                        retry.execute("BEGIN")
                        expect(admit(retry, approvals, slots, executions, approval_id, key, fingerprint),
                               ("REPLAY", winner_id), "La répétition retrouve la même exécution")
                        retry.execute("COMMIT")
                    expect(control.execute(sql.SQL("SELECT count(*) FROM {}").format(executions)).fetchone(),
                           (1,), "La répétition ne crée pas d'exécution supplémentaire")
                    expect(control.execute(sql.SQL("SELECT execution_id FROM {} WHERE id = 1").format(slots)).fetchone(),
                           (winner_id,), "Le créneau reste associé à la même exécution")
                    print("Admission expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
                finally:
                    control.execute(sql.SQL("DROP TABLE {}").format(executions))
            finally:
                control.execute(sql.SQL("DROP TABLE {}").format(slots))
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
