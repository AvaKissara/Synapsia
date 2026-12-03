#!/usr/bin/env python3
"""Synthetic transactional admission and outbox atomicity experiment."""

import queue
import sys
import threading
import uuid

from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_global_admission import admit, wait_blocked


class InjectedFailure(Exception):
    pass


def admission_with_outbox(conn, approvals, slots, executions, outbox, key, fail_before_event=False):
    status, execution_id = admit(conn, approvals, slots, executions, 1, key, "same_parameters")
    if status == "ACCEPTED":
        if fail_before_event:
            raise InjectedFailure("Failure after admission changes and before event creation")
        event_id = uuid.uuid4().hex
        conn.execute(sql.SQL("INSERT INTO {} (id, execution_id, state) VALUES (%s, %s, 'pending')").format(outbox),
                     (event_id, execution_id))
        return status, execution_id, event_id
    if status == "REPLAY":
        event = conn.execute(sql.SQL("SELECT id FROM {} WHERE execution_id = %s").format(outbox),
                             (execution_id,)).fetchone()
        if event is None:
            raise RuntimeError("Persisted execution lacks an outbox event")
        return status, execution_id, event[0]
    return status, None, None


def snapshot(conn, approvals, slots, executions, outbox):
    consumed = conn.execute(sql.SQL("SELECT consumed FROM {} WHERE id = 1").format(approvals)).fetchone()[0]
    slot = conn.execute(sql.SQL("SELECT execution_id FROM {} WHERE id = 1").format(slots)).fetchone()[0]
    n_exec = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(executions)).fetchone()[0]
    n_events = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(outbox)).fetchone()[0]
    return consumed, slot, n_exec, n_events


def main():
    suffix = uuid.uuid4().hex
    approvals = sql.Identifier("spike02_approval_" + suffix)
    slots = sql.Identifier("spike02_slot_" + suffix)
    executions = sql.Identifier("spike02_execution_" + suffix)
    outbox = sql.Identifier("spike02_outbox_" + suffix)
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, consumed boolean NOT NULL)").format(approvals))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, execution_id text)").format(slots))
            try:
                control.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, approval_id integer NOT NULL REFERENCES {}(id), "
                                        "request_key text UNIQUE NOT NULL, fingerprint text NOT NULL)")
                                .format(executions, approvals))
                try:
                    control.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, execution_id text UNIQUE NOT NULL "
                                            "REFERENCES {}(id), state text NOT NULL)").format(outbox, executions))
                    try:
                        control.execute(sql.SQL("INSERT INTO {} VALUES (1, false)").format(approvals))
                        control.execute(sql.SQL("INSERT INTO {} VALUES (1, NULL)").format(slots))
                        empty = (False, None, 0, 0)
                        print("CAS 1 — Interruption avant commit", flush=True)
                        pending = internal_connect()
                        try:
                            pending.execute("BEGIN")
                            result = admission_with_outbox(pending, approvals, slots, executions, outbox, "rollback_key")
                            expect(result[0], "ACCEPTED", "Admission et événement sont préparés")
                            expect(snapshot(control, approvals, slots, executions, outbox), empty,
                                   "Aucun changement non validé n'est visible")
                        finally:
                            pending.close()
                        expect(snapshot(control, approvals, slots, executions, outbox), empty,
                               "La fermeture annule admission, créneau et événement")

                        print("CAS 2 — Panne avant création de l'événement", flush=True)
                        with internal_connect() as failed:
                            failed.execute("BEGIN")
                            try:
                                admission_with_outbox(failed, approvals, slots, executions, outbox, "failure_key", True)
                            except InjectedFailure:
                                failed.execute("ROLLBACK")
                                print("OK La panne injectée déclenche un rollback", flush=True)
                            else:
                                raise RuntimeError("Injected failure did not occur")
                        expect(snapshot(control, approvals, slots, executions, outbox), empty,
                               "Aucune admission sans événement n'est persistée")

                        print("CAS 3 — Admission et répétition concurrente", flush=True)
                        with internal_connect() as first, internal_connect() as second:
                            first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
                            second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
                            first.execute("BEGIN")
                            first_result = admission_with_outbox(first, approvals, slots, executions, outbox, "retry_key")
                            expect(first_result[0], "ACCEPTED", "L'admission prépare un événement unique")
                            outcome = queue.Queue()

                            def retry():
                                try:
                                    second.execute("BEGIN")
                                    result = admission_with_outbox(second, approvals, slots, executions, outbox, "retry_key")
                                    second.execute("COMMIT")
                                    outcome.put((True, result))
                                except Exception as exc:
                                    outcome.put((False, type(exc).__name__))

                            thread = threading.Thread(target=retry, daemon=True)
                            thread.start()
                            try:
                                wait_blocked(control, second_pid, first_pid)
                                first.execute("COMMIT")
                                try:
                                    ok, result = outcome.get(timeout=30)
                                except queue.Empty as exc:
                                    raise RuntimeError("Concurrent replay timed out") from exc
                                if not ok:
                                    raise RuntimeError("Concurrent replay failed: " + result)
                                expect(result, ("REPLAY", first_result[1], first_result[2]),
                                       "La répétition retrouve la même exécution et le même événement")
                            finally:
                                if first.info.transaction_status != 0:
                                    first.execute("ROLLBACK")
                                thread.join(timeout=10)
                        expect(snapshot(control, approvals, slots, executions, outbox), (True, first_result[1], 1, 1),
                               "Admission, créneau et événement unique sont persistés")
                        expect(control.execute(sql.SQL("SELECT state FROM {} WHERE id = %s").format(outbox),
                                               (first_result[2],)).fetchone(), ("pending",),
                               "L'événement est en attente de publication")
                        print("Outbox expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
                    finally:
                        control.execute(sql.SQL("DROP TABLE {}").format(outbox))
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
