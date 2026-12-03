#!/usr/bin/env python3
"""Controlled worker engagement races with stop or pre-write revocation."""

import queue
import secrets
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from psycopg import sql

from spike01_commit_disconnect import connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def engage_statement(table):
    return sql.SQL("UPDATE {} SET engaged = true, session_token = %s, batch = %s "
                   "WHERE execution = 'synthetic_execution' AND generation = 1 AND attempt = 1 "
                   "AND NOT stop_requested AND NOT revoked AND NOT engaged RETURNING engaged").format(table)


def worker(table_name, row_id):
    table = sql.Identifier(table_name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with connect(password) as target, internal_connect() as internal:
        if not target.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
            raise RuntimeError("Target lock unavailable")
        target_pid = target.execute("SELECT pg_backend_pid()").fetchone()[0]
        session_token = uuid.uuid4().hex
        pid = internal.execute("SELECT pg_backend_pid()").fetchone()[0]
        print(f"READY {pid}", flush=True)
        for line in sys.stdin:
            command = line.strip()
            if command in ("PREPARE", "ENGAGE"):
                internal.execute("BEGIN")
                admitted = internal.execute(engage_statement(table), (session_token, "batch_a")).fetchone() is not None
                if command == "ENGAGE":
                    internal.execute("COMMIT")
                    print("ENGAGED" if admitted else "DENIED", flush=True)
                else:
                    print("PREPARED" if admitted else "DENIED", flush=True)
            elif command == "COMMIT":
                internal.execute("COMMIT")
                print("COMMITTED", flush=True)
            elif command == "WRITE":
                # This models a lot already engaged before a later stop request.
                admitted = internal.execute(sql.SQL("SELECT engaged, revoked, execution, generation, attempt, "
                                                    "session_token, batch FROM {}").format(table)).fetchone()
                expected = (True, False, "synthetic_execution", 1, 1, session_token, "batch_a")
                if admitted != expected or target.execute("SELECT pg_backend_pid()").fetchone()[0] != target_pid:
                    print("WRITE_DENIED", flush=True)
                    continue
                target.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                               (row_id, "spike01_worker_decision"))
                print("WRITTEN", flush=True)
            elif command == "NEXT":
                internal.execute(sql.SQL("UPDATE {} SET engaged = false").format(table))
                next_lot = internal.execute(engage_statement(table), (session_token, "batch_b")).fetchone()
                print("NEXT_ENGAGED" if next_lot else "NEXT_DENIED", flush=True)
            else:
                raise RuntimeError("Unknown worker command")


class Worker:
    def __init__(self, table_name, row_id):
        self.proc = subprocess.Popen([sys.executable, __file__, "--worker", table_name, str(row_id)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.lines.put(None)

    def send(self, command):
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()

    def receive(self, expected):
        try:
            line = self.lines.get(timeout=30)
        except queue.Empty as exc:
            raise RuntimeError("Worker response timed out") from exc
        if line is None or not (line == expected or line.startswith(expected + " ")):
            raise RuntimeError(f"Expected {expected}, received {line}")
        print("OK", line, flush=True)
        return line

    def command(self, command, expected):
        self.send(command)
        return self.receive(expected)

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def wait_blocked(control, blocked_pid, blocker_pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        blocked = control.execute("SELECT %s = ANY(pg_blocking_pids(%s))", (blocker_pid, blocked_pid)).fetchone()[0]
        if blocked:
            print("OK La décision concurrente attend le verrou de ligne", flush=True)
            return
        time.sleep(0.1)
    raise RuntimeError("Concurrent transaction not observed waiting")


def run_case(action, action_first):
    table_name = "spike01_decision_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    row_id = secrets.randbelow(2**62) + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    worker_process = None
    thread = None
    with internal_connect() as control, internal_connect() as operator, connect(password) as target_control:
        control.execute(sql.SQL("CREATE TABLE {} (engaged boolean NOT NULL, stop_requested boolean NOT NULL, "
                                "revoked boolean NOT NULL, execution text NOT NULL, generation integer NOT NULL, "
                                "attempt integer NOT NULL, session_token text, batch text)").format(table))
        try:
            control.execute(sql.SQL("INSERT INTO {} VALUES (false, false, false, 'synthetic_execution', 1, 1, NULL, NULL)").format(table))
            worker_process = Worker(table_name, row_id)
            worker_pid = int(worker_process.receive("READY").split()[1])
            operator_pid = operator.execute("SELECT pg_backend_pid()").fetchone()[0]
            if action == "stop":
                decision = sql.SQL("UPDATE {} SET stop_requested = true WHERE NOT revoked RETURNING stop_requested").format(table)
            else:
                decision = sql.SQL("UPDATE {} SET revoked = true WHERE NOT engaged AND NOT revoked RETURNING revoked").format(table)
            if action_first:
                operator.execute("BEGIN")
                expect(operator.execute(decision).fetchone(), (True,), "La décision de l'acteur est préparée")
                worker_process.send("ENGAGE")
                wait_blocked(control, worker_pid, operator_pid)
                operator.execute("COMMIT")
                worker_process.receive("DENIED")
                worker_process.command("WRITE", "WRITE_DENIED")
                if action == "revoke":
                    worker_process.command("ENGAGE", "DENIED")
                    worker_process.command("WRITE", "WRITE_DENIED")
                    print("OK Une tentative tardive ne réactive pas l'exécution révoquée", flush=True)
                expect(target_control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                              (row_id,)).fetchone()[0], 0, "Aucune écriture cible après la décision prioritaire")
            else:
                worker_process.command("PREPARE", "PREPARED")
                result = queue.Queue()

                def decide():
                    try:
                        result.put((True, operator.execute(decision).fetchone()))
                    except Exception as exc:
                        result.put((False, type(exc).__name__))

                thread = threading.Thread(target=decide, daemon=True)
                thread.start()
                wait_blocked(control, operator_pid, worker_pid)
                worker_process.command("COMMIT", "COMMITTED")
                try:
                    ok, decision_result = result.get(timeout=30)
                except queue.Empty as exc:
                    raise RuntimeError("Concurrent decision timed out") from exc
                if not ok:
                    raise RuntimeError("Concurrent decision failed: " + decision_result)
                expect(decision_result, (True,) if action == "stop" else None,
                       "La décision concurrente respecte la frontière d'engagement")
                worker_process.command("WRITE", "WRITTEN")
                expect(target_control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                              (row_id,)).fetchone(), ("spike01_worker_decision",),
                       "L'écriture du lot déjà engagé est visible")
                if action == "stop":
                    worker_process.command("NEXT", "NEXT_DENIED")
            state = control.execute(sql.SQL("SELECT engaged, stop_requested, revoked FROM {}").format(table)).fetchone()
            if action_first:
                expected = (False, action == "stop", action == "revoke")
            elif action == "stop":
                expected = (False, True, False)
            else:
                expected = (True, False, False)
            expect(state, expected, "L'état durable correspond à l'ordre observé")
            print(f"Identifiant synthétique : {row_id}", flush=True)
        finally:
            if worker_process is not None:
                worker_process.close()
            if thread is not None:
                thread.join(timeout=5)
            if operator.info.transaction_status != 0:
                operator.execute("ROLLBACK")
            control.execute(sql.SQL("DROP TABLE {}").format(table))


def main():
    for action, first, label in [("stop", True, "arrêt avant engagement"),
                                 ("stop", False, "engagement avant arrêt"),
                                 ("revoke", True, "révocation avant engagement"),
                                 ("revoke", False, "engagement avant révocation")]:
        print("CAS — " + label, flush=True)
        run_case(action, first)
    print("Worker expérimental ; SPIKE-01 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 4 and sys.argv[1] == "--worker":
            worker(sys.argv[2], int(sys.argv[3]))
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
