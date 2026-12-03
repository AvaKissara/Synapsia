#!/usr/bin/env python3
"""Atomic multi-row batch finalization with concurrent and incompatible retries."""

import queue
import sys
import threading
import time
import uuid

from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect


ROWS = [(1, "rejected"), (2, "rejected"), (3, "present_uncertain")]


def finalize(conn, batches, dispositions, rows):
    batch = conn.execute(sql.SQL("SELECT checkpoint, rejects FROM {} WHERE id = 1 FOR UPDATE").format(batches)).fetchone()
    if batch is None:
        raise RuntimeError("Missing batch")
    existing = conn.execute(sql.SQL("SELECT line_id, disposition FROM {} ORDER BY line_id").format(dispositions)).fetchall()
    desired = sorted(rows)
    if batch[0]:
        if existing != desired or batch[1] != sum(value == "rejected" for _, value in desired):
            return "INCOMPATIBLE"
        return "REPLAY"
    if existing:
        raise RuntimeError("Unexpected dispositions before finalization")
    for line_id, disposition in desired:
        conn.execute(sql.SQL("INSERT INTO {} (line_id, disposition) VALUES (%s, %s)").format(dispositions),
                     (line_id, disposition))
    rejects = sum(value == "rejected" for _, value in desired)
    conn.execute(sql.SQL("UPDATE {} SET checkpoint = true, rejects = %s WHERE id = 1").format(batches), (rejects,))
    return "FINALIZED"


def snapshot(conn, batches, dispositions):
    batch = conn.execute(sql.SQL("SELECT checkpoint, rejects FROM {} WHERE id = 1").format(batches)).fetchone()
    rows = conn.execute(sql.SQL("SELECT line_id, disposition FROM {} ORDER BY line_id").format(dispositions)).fetchall()
    return batch, rows


def wait_blocked(observer, blocked_pid, blocker_pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if observer.execute("SELECT %s = ANY(pg_blocking_pids(%s))", (blocker_pid, blocked_pid)).fetchone()[0]:
            print("OK La finalisation concurrente attend le verrou du lot", flush=True)
            return
        time.sleep(0.1)
    raise RuntimeError("Concurrent finalization was not observed waiting")


def main():
    suffix = uuid.uuid4().hex
    batches = sql.Identifier("spike01_batch_" + suffix)
    dispositions = sql.Identifier("spike01_lines_" + suffix)
    with internal_connect() as setup:
        setup.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, checkpoint boolean NOT NULL, "
                              "rejects integer NOT NULL)").format(batches))
        try:
            setup.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY, disposition text NOT NULL)")
                          .format(dispositions))
            try:
                setup.execute(sql.SQL("INSERT INTO {} VALUES (1, false, 0)").format(batches))
                print("CAS 1 — Interruption avant commit", flush=True)
                interrupted = internal_connect()
                try:
                    interrupted.execute("BEGIN")
                    expect(finalize(interrupted, batches, dispositions, ROWS), "FINALIZED",
                           "Le bilan complet est préparé dans une transaction")
                    expect(snapshot(setup, batches, dispositions), ((False, 0), []),
                           "Aucun élément non validé n'est visible")
                finally:
                    interrupted.close()
                expect(snapshot(setup, batches, dispositions), ((False, 0), []),
                       "La fermeture annule checkpoint, dispositions et compteur")

                print("CAS 2 — Finalisations concurrentes et répétition incompatible", flush=True)
                with internal_connect() as first, internal_connect() as second:
                    first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
                    second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
                    first.execute("BEGIN")
                    expect(finalize(first, batches, dispositions, ROWS), "FINALIZED",
                           "La première transaction prépare le bilan")
                    outcome = queue.Queue()

                    def compete():
                        try:
                            second.execute("BEGIN")
                            value = finalize(second, batches, dispositions, ROWS)
                            second.execute("COMMIT")
                            outcome.put((True, value))
                        except Exception as exc:
                            outcome.put((False, type(exc).__name__))

                    thread = threading.Thread(target=compete, daemon=True)
                    thread.start()
                    try:
                        wait_blocked(setup, second_pid, first_pid)
                        first.execute("COMMIT")
                        try:
                            ok, value = outcome.get(timeout=30)
                        except queue.Empty as exc:
                            raise RuntimeError("Concurrent finalization timed out") from exc
                        if not ok:
                            raise RuntimeError("Concurrent finalization failed: " + value)
                        expect(value, "REPLAY", "La répétition identique ne réapplique pas le bilan")
                    finally:
                        if first.info.transaction_status != 0:
                            first.execute("ROLLBACK")
                        thread.join(timeout=10)
                with internal_connect() as independent:
                    expect(snapshot(independent, batches, dispositions), ((True, 2), ROWS),
                           "Le checkpoint, trois dispositions et deux rejets distincts sont persistés")
                    independent.execute("BEGIN")
                    incompatible = [(1, "present_uncertain"), (2, "rejected"), (3, "present_uncertain")]
                    expect(finalize(independent, batches, dispositions, incompatible), "INCOMPATIBLE",
                           "La répétition incompatible est refusée sous verrou")
                    independent.execute("COMMIT")
                with internal_connect() as independent:
                    expect(snapshot(independent, batches, dispositions), ((True, 2), ROWS),
                           "Le bilan reste inchangé après la répétition incompatible")
                print("Finalisation expérimentale de trois lignes ; SPIKE-01 reste non qualifié.", flush=True)
            finally:
                setup.execute(sql.SQL("DROP TABLE {}").format(dispositions))
        finally:
            setup.execute(sql.SQL("DROP TABLE {}").format(batches))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
