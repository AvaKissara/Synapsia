#!/usr/bin/env python3
"""Crash a worker before or after its authority-transfer transaction commits."""

import queue
import secrets
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from psycopg import sql

from spike01_commit_disconnect import connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def worker(table_name):
    table = sql.Identifier(table_name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with connect(password) as target, internal_connect() as internal:
        if not target.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
            raise RuntimeError("Target lock unavailable")
        print("LOCKED", flush=True)
        for line in sys.stdin:
            command = line.strip()
            if command == "PREPARE":
                internal.execute("BEGIN")
                statement = sql.SQL("UPDATE {} SET generation = 2, attempt = 2, batch = 'batch_b' "
                                    "WHERE generation = 1 AND attempt = 1 RETURNING generation").format(table)
                if internal.execute(statement).fetchone() != (2,):
                    raise RuntimeError("Transfer precondition failed")
                print("TRANSFER_PREPARED", flush=True)
            elif command == "COMMIT":
                internal.execute("COMMIT")
                print("TRANSFER_COMMITTED", flush=True)
            else:
                raise RuntimeError("Unknown worker command")


class Worker:
    def __init__(self, table_name):
        self.proc = subprocess.Popen([sys.executable, __file__, "--worker", table_name],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.lines.put(None)

    def receive(self, expected):
        try:
            line = self.lines.get(timeout=30)
        except queue.Empty as exc:
            raise RuntimeError("Worker response timed out") from exc
        if line != expected:
            raise RuntimeError(f"Expected {expected}, received {line}")
        print("OK", line, flush=True)

    def command(self, value, expected):
        self.proc.stdin.write(value + "\n")
        self.proc.stdin.flush()
        self.receive(expected)

    def kill(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.proc.stdin.close()
        self.proc.stdout.close()


def run_case(after_commit):
    table_name = "spike01_transfer_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    row_id = secrets.randbelow(2**62) + 1
    name = "spike01_transfer_" + uuid.uuid4().hex
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    process = None
    with internal_connect() as internal, connect(password) as recovery, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (generation integer NOT NULL, attempt integer NOT NULL, "
                                 "batch text NOT NULL, resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, 1, 'batch_a', NULL)").format(table))
            process = Worker(table_name)
            process.receive("LOCKED")
            process.command("PREPARE", "TRANSFER_PREPARED")
            query = sql.SQL("SELECT generation, attempt, batch FROM {}").format(table)
            expect(internal.execute(query).fetchone(), (1, 1, "batch_a"),
                   "Le transfert non validé n'est pas visible")
            if after_commit:
                process.command("COMMIT", "TRANSFER_COMMITTED")
                expect(internal.execute(query).fetchone(), (2, 2, "batch_b"),
                       "Le transfert validé est durable")
            process.kill()
            process = None
            print("OK Worker B interrompu avant écriture cible", flush=True)
            expected = (2, 2, "batch_b") if after_commit else (1, 1, "batch_a")
            expect(internal.execute(query).fetchone(), expected, "L'état durable correspond à la frontière de commit")
            recovery.execute("SET statement_timeout = '10s'")
            recovery.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
            try:
                expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                       (row_id,)).fetchone()[0], 0,
                       "La ligne cible du lot précédent est absente")
                next_generation = 3 if after_commit else 2
                transfer = sql.SQL("UPDATE {} SET generation = %s, attempt = %s, batch = 'batch_next', "
                                   "resolution = 'absent' WHERE generation = %s AND attempt = %s "
                                   "RETURNING generation, resolution").format(table)
                expect(internal.execute(transfer, (next_generation, next_generation, expected[0], expected[1])).fetchone(),
                       (next_generation, "absent"), "La reprise enregistre la résolution avant le nouveau lot")
                recovery.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                                 (row_id, name))
                expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                       (row_id,)).fetchone(), (name,), "L'écriture de reprise est visible indépendamment")
            finally:
                recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            print(f"Identifiant synthétique conservé : {row_id}", flush=True)
        finally:
            if process is not None:
                process.kill()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def main():
    print("CAS 1 — Interruption avant commit du transfert", flush=True)
    run_case(False)
    print("CAS 2 — Interruption après commit du transfert", flush=True)
    run_case(True)
    print("Transfert expérimental ; SPIKE-01 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--worker":
            worker(sys.argv[2])
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
