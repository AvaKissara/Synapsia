#!/usr/bin/env python3
"""Two real worker processes using a deliberately limited authority protocol."""

import os
import queue
import secrets
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy, connect
from spike01_batch_finalization import wait_blocked
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def admin_connect():
    password = Path("/run/secrets/target_admin_password").read_text(encoding="utf-8").strip()
    return psycopg.connect(host="postgres-target", dbname="synapsia_target", user="target_admin",
                           password=password, sslmode="disable", connect_timeout=10, autocommit=True)


def worker(table_name, identity, row_a, row_b):
    table = sql.Identifier(table_name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    token = uuid.uuid4().hex
    execution = "synthetic_execution"
    generation, attempt, batch = {"A": (1, 1, "batch_a"), "B": (2, 2, "batch_b"),
                                  "C": (3, 3, "batch_c"), "D": (2, 2, "batch_b")}[identity]
    target_proxy = Proxy() if identity == "D" else None
    target = connect(password, target_proxy.port, "127.0.0.1") if target_proxy else connect(password)
    internal = internal_connect()
    holds_lock = False
    authorized_target = None

    def valid_authority():
        if not holds_lock or authorized_target is not target:
            return False
        query = sql.SQL("SELECT count(*) FROM {} WHERE execution = %s AND generation = %s "
                        "AND attempt = %s AND session_token = %s AND batch = %s").format(table)
        return internal.execute(query, (execution, generation, attempt, token, batch)).fetchone() == (1,)

    try:
        print("READY", flush=True)
        for line in sys.stdin:
            command = line.strip()
            if command == "TRY":
                if holds_lock:
                    # Session advisory locks are reentrant; do not silently
                    # increase their acquisition count on a duplicate request.
                    print("ALREADY_HELD", flush=True)
                else:
                    holds_lock = target.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]
                    print("LOCKED" if holds_lock else "BUSY", flush=True)
            elif command == "CLAIM":
                if not holds_lock:
                    raise RuntimeError("Authority requested without target lock")
                query = sql.SQL("UPDATE {} SET session_token = %s, batch = %s WHERE execution = %s "
                                "AND generation = %s AND attempt = %s AND session_token IS NULL RETURNING generation").format(table)
                result = internal.execute(query, (token, batch, execution, generation, attempt)).fetchone()
                if result != (generation,):
                    raise RuntimeError("Initial authority denied")
                authorized_target = target
                pid = target.execute("SELECT pg_backend_pid()").fetchone()[0]
                print(f"AUTHORIZED {pid}", flush=True)
            elif command == "TAKEOVER":
                if not holds_lock:
                    raise RuntimeError("Takeover without target lock")
                # Resolve the previously engaged row while the target lock is held.
                present = target.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                         (row_a,)).fetchone()
                if present not in (None, ("synthetic_a",)):
                    raise RuntimeError("Unexpected earlier batch effect")
                resolution = "present_conforme_origine_incertaine" if present else "absent"
                query = sql.SQL("UPDATE {} SET generation = 2, attempt = 2, session_token = %s, batch = 'batch_b', "
                                "previous_resolution = %s WHERE execution = %s AND generation = 1 "
                                "AND attempt = 1 AND batch = 'batch_a' RETURNING generation").format(table)
                if internal.execute(query, (token, resolution, execution)).fetchone() != (2,):
                    raise RuntimeError("Takeover authority denied")
                authorized_target = target
                print("TAKEN_OVER " + resolution, flush=True)
            elif command == "TAKEOVER_UNCERTAIN":
                if not holds_lock or identity != "B":
                    raise RuntimeError("Invalid uncertain transfer")
                previous = target.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                          (row_a,)).fetchone()
                if previous is not None:
                    raise RuntimeError("Previous lot unexpectedly present")
                internal_password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
                proxy = Proxy(host="postgres-internal")
                uncertain = None
                try:
                    uncertain = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                                user="synapsia_admin", password=internal_password,
                                                sslmode="disable", connect_timeout=10, autocommit=True,
                                                cursor_factory=psycopg.ClientCursor)
                    uncertain.execute("BEGIN")
                    query = sql.SQL("UPDATE {} SET generation = 2, attempt = 2, session_token = %s, "
                                    "batch = 'batch_b', previous_resolution = 'absent' "
                                    "WHERE execution = %s AND generation = 1 AND attempt = 1 "
                                    "RETURNING generation").format(table)
                    if uncertain.execute(query, (token, execution)).fetchone() != (2,):
                        raise RuntimeError("Uncertain transfer precondition failed")
                    proxy.intercept_commit.set()
                    try:
                        uncertain.execute("COMMIT")
                    except psycopg.Error:
                        pass
                    else:
                        raise RuntimeError("Transfer commit unexpectedly confirmed")
                    if not proxy.commit_response_seen.wait(timeout=10):
                        raise RuntimeError("Internal COMMIT response not intercepted")
                    print("TRANSFER_UNCERTAIN", flush=True)
                finally:
                    if uncertain is not None:
                        uncertain.close()
                    proxy.close()
            elif command == "RESOLVE_DIVERGENT":
                if not holds_lock or identity != "B":
                    raise RuntimeError("Divergence resolution without target lock")
                previous = target.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                          (row_a,)).fetchone()
                if previous != ("synthetic_divergent",):
                    raise RuntimeError("Divergent fixture not found")
                query = sql.SQL("UPDATE {} SET previous_resolution = 'blocked_divergent' "
                                "WHERE execution = %s AND generation = 1 AND attempt = 1 "
                                "AND batch = 'batch_a' RETURNING previous_resolution").format(table)
                if internal.execute(query, (execution,)).fetchone() != ("blocked_divergent",):
                    raise RuntimeError("Blocked state could not be recorded")
                print("BLOCKED_DIVERGENT", flush=True)
            elif command == "TRY_NEW_BATCH":
                if identity not in ("B", "D"):
                    raise RuntimeError("Invalid new batch request")
                if not holds_lock:
                    print("NEW_BATCH_DENIED", flush=True)
                    continue
                query = sql.SQL("UPDATE {} SET generation = 2, attempt = 2, session_token = %s, "
                                "batch = 'batch_b' WHERE execution = %s AND generation = 1 AND attempt = 1 "
                                "AND previous_resolution IN ('absent', 'present_conforme_origine_incertaine', 'rejet_divergence') "
                                "RETURNING generation").format(table)
                result = internal.execute(query, (token, execution)).fetchone()
                if result:
                    authorized_target = target
                print("NEW_BATCH_ENGAGED" if result else "NEW_BATCH_DENIED", flush=True)
            elif command == "LOSE_TARGET":
                if identity != "D" or target_proxy is None or not holds_lock:
                    raise RuntimeError("Target interruption unavailable")
                target_proxy.close()
                try:
                    target.execute("SELECT 1")
                except psycopg.Error:
                    holds_lock = False
                else:
                    raise RuntimeError("Target connection unexpectedly available")
                query = sql.SQL("UPDATE {} SET previous_resolution = 'blocked_unavailable' "
                                "WHERE execution = %s AND generation = 1 AND attempt = 1 "
                                "AND batch = 'batch_a' RETURNING previous_resolution").format(table)
                if internal.execute(query, (execution,)).fetchone() != ("blocked_unavailable",):
                    raise RuntimeError("Unavailable state could not be recorded")
                print("BLOCKED_UNAVAILABLE", flush=True)
            elif command == "REJECT_DIVERGENCE":
                if not holds_lock or identity != "B":
                    raise RuntimeError("Divergence rejection without target lock")
                query = sql.SQL("UPDATE {} SET previous_resolution = 'rejet_divergence' "
                                "WHERE execution = %s AND generation = 1 AND attempt = 1 "
                                "AND previous_resolution = 'blocked_divergent' RETURNING previous_resolution").format(table)
                if internal.execute(query, (execution,)).fetchone() != ("rejet_divergence",):
                    raise RuntimeError("Divergence disposition could not be recorded")
                print("DIVERGENCE_REJECTED", flush=True)
            elif command == "TAKEOVER_NEXT":
                if not holds_lock or identity != "C":
                    raise RuntimeError("Invalid next takeover")
                previous = target.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                          (row_b,)).fetchone()
                if previous not in (None, ("synthetic_b",)):
                    raise RuntimeError("Uncertain worker's batch diverges")
                resolution = "present_conforme_origine_incertaine" if previous else "absent"
                query = sql.SQL("UPDATE {} SET generation = 3, attempt = 3, session_token = %s, "
                                "batch = 'batch_c', previous_resolution = %s "
                                "WHERE execution = %s AND generation = 2 AND attempt = 2 AND batch = 'batch_b' "
                                "RETURNING generation").format(table)
                if internal.execute(query, (token, resolution, execution)).fetchone() != (3,):
                    raise RuntimeError("Next takeover precondition failed")
                authorized_target = target
                print("TAKEN_OVER_NEXT " + resolution, flush=True)
            elif command == "RESOLVE_STOP":
                if not holds_lock or identity != "C":
                    raise RuntimeError("Stopped resolution without target lock")
                previous = target.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                          (row_b,)).fetchone()
                if previous != ("synthetic_b",):
                    raise RuntimeError("Expected conforming uncertain lot not found")
                query = sql.SQL("UPDATE {} SET previous_resolution = 'present_conforme_origine_incertaine' "
                                "WHERE execution = %s AND generation = 2 AND attempt = 2 "
                                "AND batch = 'batch_b' AND stop_requested RETURNING previous_resolution").format(table)
                if internal.execute(query, (execution,)).fetchone() != ("present_conforme_origine_incertaine",):
                    raise RuntimeError("Stopped resolution could not be recorded")
                print("STOPPED_RESOLUTION_RECORDED", flush=True)
            elif command == "TRY_NEXT_STOP":
                if not holds_lock or identity != "C":
                    raise RuntimeError("Next engagement requested without target lock")
                query = sql.SQL("UPDATE {} SET generation = 3, attempt = 3, session_token = %s, batch = 'batch_c' "
                                "WHERE execution = %s AND generation = 2 AND attempt = 2 "
                                "AND NOT stop_requested RETURNING generation").format(table)
                result = internal.execute(query, (token, execution)).fetchone()
                print("NEXT_ENGAGED" if result else "NEXT_STOP_DENIED", flush=True)
            elif command == "WRITE_UNCERTAIN":
                if not holds_lock or identity != "D" or target_proxy is None:
                    raise RuntimeError("Invalid uncertain target commit")
                if not valid_authority():
                    raise RuntimeError("Target write authority denied")
                target.execute("BEGIN")
                target.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                               (row_b, "synthetic_b"))
                target_proxy.intercept_commit.set()
                try:
                    target.execute("COMMIT")
                except psycopg.Error:
                    holds_lock = False
                else:
                    raise RuntimeError("Target commit unexpectedly confirmed")
                if not target_proxy.commit_response_seen.wait(timeout=10):
                    raise RuntimeError("Target COMMIT response not intercepted")
                print("TARGET_COMMIT_UNCERTAIN", flush=True)
            elif command == "WRITE_GATED":
                if not holds_lock or identity != "C":
                    raise RuntimeError("Gated write without target lock")
                query = sql.SQL("SELECT count(*) FROM {} WHERE execution = %s AND generation = %s "
                                "AND attempt = %s AND session_token = %s AND batch = %s AND checkpoint").format(table)
                if (not valid_authority() or
                        internal.execute(query, (execution, generation, attempt, token, batch)).fetchone() != (1,)):
                    print("CHECKPOINT_WRITE_DENIED", flush=True)
                    continue
                target.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                               (row_a + 2, "synthetic_next"))
                print("CHECKPOINT_WRITE_DONE", flush=True)
            elif command == "RESOLVE_CHECKPOINT":
                if not holds_lock or identity != "C":
                    raise RuntimeError("Resolution without target lock")
                previous = target.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                          (row_b,)).fetchone()
                if previous != ("synthetic_b",):
                    raise RuntimeError("Expected conforming uncertain lot not found")
                query = sql.SQL("UPDATE {} SET previous_resolution = 'present_conforme_origine_incertaine' "
                                "WHERE execution = %s AND generation = 2 AND attempt = 2 AND batch = 'batch_b' "
                                "AND NOT checkpoint RETURNING previous_resolution").format(table)
                if internal.execute(query, (execution,)).fetchone() != ("present_conforme_origine_incertaine",):
                    raise RuntimeError("Resolution could not be recorded")
                print("CHECKPOINT_RESOLUTION_RECORDED", flush=True)
            elif command == "AUTHORIZE_AFTER_CHECKPOINT":
                if not holds_lock or identity != "C":
                    raise RuntimeError("Authorization without target lock")
                query = sql.SQL("UPDATE {} SET generation = 3, attempt = 3, session_token = %s, batch = 'batch_c' "
                                "WHERE execution = %s AND generation = 2 AND attempt = 2 AND batch = 'batch_b' "
                                "AND previous_resolution = 'present_conforme_origine_incertaine' AND checkpoint "
                                "RETURNING generation").format(table)
                if internal.execute(query, (token, execution)).fetchone() != (3,):
                    print("CHECKPOINT_AUTH_DENIED", flush=True)
                else:
                    authorized_target = target
                    print("CHECKPOINT_AUTHORIZED", flush=True)
            elif command == "WRITE":
                if not valid_authority():
                    print("DENIED", flush=True)
                    continue
                row_id, value = {"A": (row_a, "synthetic_a"), "B": (row_b, "synthetic_b"),
                                 "C": (row_b, "synthetic_c")}[identity]
                target.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                               (row_id, value))
                print("WRITTEN", flush=True)
            elif command == "PING":
                try:
                    target.execute("SELECT 1")
                except psycopg.Error:
                    holds_lock = False
                    authorized_target = None
                    print("LOST", flush=True)
                else:
                    print("ALIVE", flush=True)
            elif command == "RECONNECT_HOLD":
                target.close()
                authorized_target = None
                target = connect(password)
                holds_lock = target.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]
                print("RECONNECTED_LOCKED" if holds_lock else "BUSY", flush=True)
            elif command == "RECONNECT_STALE":
                target.close()
                authorized_target = None
                target = connect(password)
                holds_lock = target.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]
                if not holds_lock:
                    print("BUSY", flush=True)
                    continue
                query = sql.SQL("SELECT count(*) FROM {} WHERE execution = %s AND generation = %s "
                                "AND attempt = %s AND session_token = %s AND batch = %s").format(table)
                # The worker must reject this token even when the durable tuple
                # remains current: the original physical session has ended.
                still_current = internal.execute(query, (execution, generation, attempt, token, batch)).fetchone()[0]
                target.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
                holds_lock = False
                print("STALE_DENIED " + ("tuple_current" if still_current else "tuple_obsolete"), flush=True)
            elif command == "RELEASE":
                if not holds_lock or not target.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,)).fetchone()[0]:
                    raise RuntimeError("Expected lock not held")
                holds_lock = False
                authorized_target = None
                print("RELEASED", flush=True)
            elif command == "EXIT":
                return
            else:
                raise RuntimeError("Unknown worker command")
    finally:
        target.close()
        internal.close()
        if target_proxy is not None:
            target_proxy.close()


class Worker:
    def __init__(self, table, identity, row_a, row_b):
        self.proc = subprocess.Popen([sys.executable, __file__, "--worker", table, identity,
                                      str(row_a), str(row_b)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.receive("READY")

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.lines.put(None)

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
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()
        return self.receive(expected)

    def suspend(self):
        os.kill(self.proc.pid, signal.SIGSTOP)
        _, state = os.waitpid(self.proc.pid, os.WUNTRACED)
        if not os.WIFSTOPPED(state):
            raise RuntimeError("Worker suspension not confirmed")
        print("OK Worker A suspendu", flush=True)

    def resume(self):
        os.kill(self.proc.pid, signal.SIGCONT)
        print("OK Worker A réveillé", flush=True)

    def close(self):
        if self.proc.poll() is None:
            os.kill(self.proc.pid, signal.SIGCONT)
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def run_case(terminate_session):
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    writer_password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(writer_password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            b = Worker(table_name, "B", base, base + 1)
            workers.append(b)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            b.command("TRY", "BUSY")
            expect(internal.execute(sql.SQL("SELECT generation, attempt FROM {}").format(table)).fetchone(),
                   (1, 1), "La suspicion n'a pas transféré l'autorité")
            if terminate_session:
                expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                       "L'administrateur termine la session synthétique de A")
                expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                       (0,), "La fin de session de A est confirmée")
                b.command("TRY", "LOCKED")
                b.command("TAKEOVER", "TAKEN_OVER absent")
                b.command("WRITE", "WRITTEN")
                a.resume()
                a.command("PING", "LOST")
                a.command("RECONNECT_STALE", "BUSY")
                b.command("RELEASE", "RELEASED")
                a.command("RECONNECT_STALE", "STALE_DENIED")
                expected_a = None
            else:
                a.resume()
                a.command("WRITE", "WRITTEN")
                a.command("RELEASE", "RELEASED")
                b.command("TRY", "LOCKED")
                b.command("TAKEOVER", "TAKEN_OVER present_conforme_origine_incertaine")
                b.command("WRITE", "WRITTEN")
                b.command("RELEASE", "RELEASED")
                expected_a = ("synthetic_a",)
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   expected_a, "La cible indépendante confirme l'effet du lot A")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                   ("synthetic_b",), "La cible indépendante confirme l'effet du lot B")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_continuity_case(crash_replacement):
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            b = Worker(table_name, "B", base, base + 1)
            workers.append(b)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                   "L'administrateur termine la session synthétique de A")
            expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                   (0,), "La fin de session de A est confirmée")
            if not crash_replacement:
                a.resume()
                a.command("PING", "LOST")
                a.command("RECONNECT_HOLD", "RECONNECTED_LOCKED")
                a.command("WRITE", "DENIED")
                expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                       (0,), "Le chemin normal d'écriture refuse l'ancienne autorisation après reconnexion")
                a.command("RELEASE", "RELEASED")
                a.command("RECONNECT_STALE", "STALE_DENIED tuple_current")
                expect(internal.execute(sql.SQL("SELECT generation, attempt FROM {}").format(table)).fetchone(),
                       (1, 1), "Le refus est appliqué même si l'ancienne génération reste courante")
                b.command("TRY", "LOCKED")
            else:
                b.command("TRY", "LOCKED")
                # Abruptly interrupt B before it records the takeover.
                b.proc.kill()
                b.proc.wait(timeout=5)
                print("OK Worker B interrompu avant transfert d'autorité", flush=True)
                expect(internal.execute(sql.SQL("SELECT generation, attempt FROM {}").format(table)).fetchone(),
                       (1, 1), "Aucun transfert d'autorité n'a été enregistré")
                # Direct process death closes the target connection. The lock
                # attempt is fail-closed if the server has not yet observed it.
                replacement = Worker(table_name, "B", base, base + 1)
                workers.append(replacement)
                replacement.command("TRY", "LOCKED")
                b = replacement
            b.command("TAKEOVER", "TAKEN_OVER absent")
            b.command("WRITE", "WRITTEN")
            b.command("RELEASE", "RELEASED")
            if crash_replacement:
                a.resume()
                a.command("PING", "LOST")
                a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   None, "Aucun effet du lot A n'est visible")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                   ("synthetic_b",), "L'effet du lot B est confirmé indépendamment")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_uncertain_transfer_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            b = Worker(table_name, "B", base, base + 1)
            workers.append(b)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            b.command("TRY", "BUSY")
            expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                   "L'administrateur termine la session synthétique de A")
            expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                   (0,), "La fin de session de A est confirmée")
            b.command("TRY", "LOCKED")
            b.command("TAKEOVER_UNCERTAIN", "TRANSFER_UNCERTAIN")
            # The worker does not infer a failed transfer from its lost reply.
            b.proc.kill()
            b.proc.wait(timeout=5)
            print("OK Worker B interrompu après perte de confirmation", flush=True)
            c = Worker(table_name, "C", base, base + 1)
            workers.append(c)
            c.command("TRY", "LOCKED")
            expect(internal.execute(sql.SQL("SELECT generation, attempt, batch FROM {}").format(table)).fetchone(),
                   (2, 2, "batch_b"), "La reprise relit le transfert effectivement validé")
            c.command("TAKEOVER_NEXT", "TAKEN_OVER_NEXT absent")
            c.command("WRITE", "WRITTEN")
            c.command("RELEASE", "RELEASED")
            a.resume()
            a.command("PING", "LOST")
            a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   None, "Aucun effet du lot A n'est visible")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                   ("synthetic_c",), "Seul l'effet du lot de reprise est visible")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_uncertain_target_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            d = Worker(table_name, "D", base, base + 1)
            workers.append(d)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            d.command("TRY", "BUSY")
            expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                   "L'administrateur termine la session synthétique de A")
            expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                   (0,), "La fin de session de A est confirmée")
            d.command("TRY", "LOCKED")
            d.command("TAKEOVER", "TAKEN_OVER absent")
            d.command("WRITE_UNCERTAIN", "TARGET_COMMIT_UNCERTAIN")
            d.proc.kill()
            d.proc.wait(timeout=5)
            print("OK Worker D interrompu après perte de confirmation cible", flush=True)
            c = Worker(table_name, "C", base, base + 1)
            workers.append(c)
            c.command("TRY", "LOCKED")
            expect(internal.execute(sql.SQL("SELECT generation, attempt, batch FROM {}").format(table)).fetchone(),
                   (2, 2, "batch_b"), "La reprise retrouve le lot cible incertain")
            c.command("TAKEOVER_NEXT", "TAKEN_OVER_NEXT present_conforme_origine_incertaine")
            expect(internal.execute(sql.SQL("SELECT previous_resolution FROM {}").format(table)).fetchone(),
                   ("present_conforme_origine_incertaine",), "La résolution prudente est persistée")
            c.command("RELEASE", "RELEASED")
            a.resume()
            a.command("PING", "LOST")
            a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   None, "Aucun effet du lot A n'est visible")
            expect(control.execute("SELECT count(*), min(name) FROM public.experimental_clients WHERE client_id = %s",
                                   (base + 1,)).fetchone(), (1, "synthetic_b"),
                   "Une seule ligne conforme du lot incertain est visible")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_divergent_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            # Fixture simulates a conflicting target row; it does not claim that
            # an external writer is allowed during a real migration.
            control.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                            (base, "synthetic_divergent"))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            b = Worker(table_name, "B", base, base + 1)
            workers.append(b)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            b.command("TRY", "BUSY")
            expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                   "L'administrateur termine la session synthétique de A")
            expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                   (0,), "La fin de session de A est confirmée")
            b.command("TRY", "LOCKED")
            b.command("RESOLVE_DIVERGENT", "BLOCKED_DIVERGENT")
            b.command("TRY_NEW_BATCH", "NEW_BATCH_DENIED")
            b.command("RESOLVE_DIVERGENT", "BLOCKED_DIVERGENT")
            b.command("TRY_NEW_BATCH", "NEW_BATCH_DENIED")
            expect(internal.execute(sql.SQL("SELECT generation, attempt, batch, previous_resolution FROM {}").format(table)).fetchone(),
                   (1, 1, "batch_a", "blocked_divergent"), "Le créneau expérimental reste réservé et bloqué")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   ("synthetic_divergent",), "La ligne divergente reste inchangée")
            expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                   (0,), "Le lot suivant n'a produit aucune écriture")
            b.command("REJECT_DIVERGENCE", "DIVERGENCE_REJECTED")
            b.command("TRY_NEW_BATCH", "NEW_BATCH_ENGAGED")
            b.command("WRITE", "WRITTEN")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   ("synthetic_divergent",), "La ligne rejetée demeure inchangée")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                   ("synthetic_b",), "Le lot suivant écrit après résolution du rejet")
            b.command("RELEASE", "RELEASED")
            a.resume()
            a.command("PING", "LOST")
            a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
            expect(internal.execute(sql.SQL("SELECT previous_resolution FROM {}").format(table)).fetchone(),
                   ("rejet_divergence",), "La disposition de rejet subsiste après réveil de A")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_unavailable_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            d = Worker(table_name, "D", base, base + 1)
            workers.append(d)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            d.command("TRY", "BUSY")
            expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                   "L'administrateur termine la session synthétique de A")
            expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                   (0,), "La fin de session de A est confirmée")
            d.command("TRY", "LOCKED")
            d.command("LOSE_TARGET", "BLOCKED_UNAVAILABLE")
            d.command("TRY_NEW_BATCH", "NEW_BATCH_DENIED")
            d.command("TRY_NEW_BATCH", "NEW_BATCH_DENIED")
            expect(internal.execute(sql.SQL("SELECT generation, attempt, batch, previous_resolution FROM {}").format(table)).fetchone(),
                   (1, 1, "batch_a", "blocked_unavailable"), "Le créneau expérimental reste réservé et bloqué")
            expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id IN (%s, %s)",
                                   (base, base + 1)).fetchone(), (0,), "Aucun lot n'a produit d'effet cible")
            b = Worker(table_name, "B", base, base + 1)
            workers.append(b)
            b.command("TRY", "LOCKED")
            b.command("TAKEOVER", "TAKEN_OVER absent")
            b.command("WRITE", "WRITTEN")
            b.command("RELEASE", "RELEASED")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                   ("synthetic_b",), "La reprise écrit seulement après lecture de la cible")
            a.resume()
            a.command("PING", "LOST")
            a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_stop_uncertain_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text, "
                                 "stop_requested boolean NOT NULL DEFAULT false)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            d = Worker(table_name, "D", base, base + 1)
            workers.append(d)
            a.command("TRY", "LOCKED")
            pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
            a.suspend()
            d.command("TRY", "BUSY")
            expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                   "L'administrateur termine la session synthétique de A")
            expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                   (0,), "La fin de session de A est confirmée")
            d.command("TRY", "LOCKED")
            d.command("TAKEOVER", "TAKEN_OVER absent")
            d.command("WRITE_UNCERTAIN", "TARGET_COMMIT_UNCERTAIN")
            expect(internal.execute(sql.SQL("UPDATE {} SET stop_requested = true WHERE generation = 2 "
                                            "AND batch = 'batch_b' RETURNING stop_requested").format(table)).fetchone(),
                   (True,), "L'intention d'arrêt est persistée après engagement")
            d.proc.kill()
            d.proc.wait(timeout=5)
            print("OK Worker D interrompu avec lot incertain et arrêt demandé", flush=True)
            c = Worker(table_name, "C", base, base + 1)
            workers.append(c)
            c.command("TRY", "LOCKED")
            c.command("RESOLVE_STOP", "STOPPED_RESOLUTION_RECORDED")
            c.command("TRY_NEXT_STOP", "NEXT_STOP_DENIED")
            c.command("TRY_NEXT_STOP", "NEXT_STOP_DENIED")
            expect(internal.execute(sql.SQL("SELECT generation, batch, previous_resolution, stop_requested FROM {}").format(table)).fetchone(),
                   (2, "batch_b", "present_conforme_origine_incertaine", True),
                   "La résolution est enregistrée et l'arrêt reste conservé")
            expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   None, "Aucun effet du lot A n'est visible")
            expect(control.execute("SELECT count(*), min(name) FROM public.experimental_clients WHERE client_id = %s",
                                   (base + 1,)).fetchone(), (1, "synthetic_b"),
                   "Une seule ligne conforme du lot incertain est visible")
            c.command("RELEASE", "RELEASED")
            a.resume()
            a.command("PING", "LOST")
            a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
            print(f"Identifiants synthétiques : {base}, {base + 1}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_checkpoint_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    dispositions = sql.Identifier("spike01_proofs_" + uuid.uuid4().hex)
    base = secrets.randbelow(2**60) * 4 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, admin_connect() as admin, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text, "
                                 "checkpoint boolean NOT NULL DEFAULT false, reject_count integer NOT NULL DEFAULT 0)").format(table))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (line_id bigint PRIMARY KEY, disposition text NOT NULL)")
                             .format(dispositions))
            try:
                internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                         "('synthetic_execution', 1, 1)").format(table))
                # Synthetic target fixtures representing two separate divergent keys.
                control.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s), (%s, %s)",
                                (base + 3, "synthetic_divergent_1", base + 4, "synthetic_divergent_2"))
                a = Worker(table_name, "A", base, base + 1)
                workers.append(a)
                d = Worker(table_name, "D", base, base + 1)
                workers.append(d)
                a.command("TRY", "LOCKED")
                pid = int(a.command("CLAIM", "AUTHORIZED").split()[1])
                a.suspend()
                d.command("TRY", "BUSY")
                expect(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone(), (True,),
                       "L'administrateur termine la session synthétique de A")
                expect(admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone(),
                       (0,), "La fin de session de A est confirmée")
                d.command("TRY", "LOCKED")
                d.command("TAKEOVER", "TAKEN_OVER absent")
                d.command("WRITE_UNCERTAIN", "TARGET_COMMIT_UNCERTAIN")
                d.proc.kill()
                d.proc.wait(timeout=5)
                c = Worker(table_name, "C", base, base + 1)
                workers.append(c)
                c.command("TRY", "LOCKED")
                c.command("RESOLVE_CHECKPOINT", "CHECKPOINT_RESOLUTION_RECORDED")
                expect(control.execute("SELECT client_id, name FROM public.experimental_clients "
                                       "WHERE client_id IN (%s, %s) ORDER BY client_id", (base + 3, base + 4)).fetchall(),
                       [(base + 3, "synthetic_divergent_1"), (base + 4, "synthetic_divergent_2")],
                       "Les deux valeurs divergentes sont constatées indépendamment")
                c.command("AUTHORIZE_AFTER_CHECKPOINT", "CHECKPOINT_AUTH_DENIED")
                c.command("WRITE_GATED", "CHECKPOINT_WRITE_DENIED")
                # Finalization is tested on its own connection while C retains
                # the target lock; closing an uncommitted transaction rolls it back.
                interrupted = internal_connect()
                try:
                    interrupted.execute("BEGIN")
                    interrupted.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'present_conforme_origine_incertaine')")
                                        .format(dispositions), (base + 1,))
                    interrupted.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'rejet_divergence'), (%s, 'rejet_divergence')")
                                        .format(dispositions), (base + 3, base + 4))
                    interrupted.execute(sql.SQL("UPDATE {} SET checkpoint = true, reject_count = 2 WHERE execution = 'synthetic_execution'")
                                        .format(table))
                finally:
                    interrupted.close()
                expect(internal.execute(sql.SQL("SELECT checkpoint, reject_count FROM {}").format(table)).fetchone(),
                       (False, 0), "Le checkpoint et le compteur non validés sont absents")
                expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(dispositions)).fetchone(),
                       (0,), "La disposition non validée est absente")
                c.command("WRITE_GATED", "CHECKPOINT_WRITE_DENIED")
                expected_rows = [(base + 1, "present_conforme_origine_incertaine"),
                                 (base + 3, "rejet_divergence"), (base + 4, "rejet_divergence")]
                outcome = queue.Queue()
                with internal_connect() as duplicate, internal_connect() as observer:
                    first_pid = internal.execute("SELECT pg_backend_pid()").fetchone()[0]
                    duplicate_pid = duplicate.execute("SELECT pg_backend_pid()").fetchone()[0]
                    internal.execute("BEGIN")
                    thread = None
                    try:
                        internal.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'present_conforme_origine_incertaine')")
                                         .format(dispositions), (base + 1,))
                        internal.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'rejet_divergence'), (%s, 'rejet_divergence')")
                                         .format(dispositions), (base + 3, base + 4))
                        count = internal.execute(sql.SQL("SELECT count(*) FROM {} WHERE disposition = 'rejet_divergence'")
                                                 .format(dispositions)).fetchone()[0]
                        changed = internal.execute(sql.SQL("UPDATE {} SET checkpoint = true, reject_count = %s "
                                                           "WHERE execution = 'synthetic_execution' AND NOT checkpoint "
                                                           "AND previous_resolution = 'present_conforme_origine_incertaine' "
                                                           "RETURNING checkpoint").format(table), (count,)).fetchone()
                        expect(changed, (True,), "La première finalisation prépare le checkpoint")

                        def retry_finalization():
                            try:
                                duplicate.execute("BEGIN")
                                state = duplicate.execute(sql.SQL("SELECT checkpoint, reject_count FROM {} "
                                                                  "WHERE execution = 'synthetic_execution' FOR UPDATE")
                                                          .format(table)).fetchone()
                                rows = duplicate.execute(sql.SQL("SELECT line_id, disposition FROM {} ORDER BY line_id")
                                                         .format(dispositions)).fetchall()
                                if state != (True, 2) or rows != expected_rows:
                                    raise RuntimeError("Persisted finalization does not match retry")
                                duplicate.execute("COMMIT")
                                outcome.put((True, "REPLAY"))
                            except Exception as exc:
                                outcome.put((False, type(exc).__name__))

                        thread = threading.Thread(target=retry_finalization, daemon=True)
                        thread.start()
                        wait_blocked(observer, duplicate_pid, first_pid)
                        internal.execute("COMMIT")
                        try:
                            ok, result = outcome.get(timeout=30)
                        except queue.Empty as exc:
                            raise RuntimeError("Concurrent finalization timed out") from exc
                        if not ok:
                            raise RuntimeError("Concurrent finalization failed: " + result)
                        expect(result, "REPLAY", "La répétition concurrente reconnaît le bilan existant")
                    finally:
                        if internal.info.transaction_status != 0:
                            internal.execute("ROLLBACK")
                        if thread is not None:
                            thread.join(timeout=10)
                expect(internal.execute(sql.SQL("SELECT checkpoint, reject_count FROM {}").format(table)).fetchone(),
                       (True, 2), "Le checkpoint et les deux rejets distincts sont persistés")
                expect(internal.execute(sql.SQL("SELECT disposition FROM {} WHERE line_id = %s").format(dispositions),
                                        (base + 1,)).fetchone(), ("present_conforme_origine_incertaine",),
                       "La disposition correspondante est persistée")
                expect(internal.execute(sql.SQL("SELECT count(*) FROM {} WHERE disposition = 'rejet_divergence'")
                                        .format(dispositions)).fetchone(), (2,), "Les deux rejets sont persistés")
                with internal_connect() as inconsistent:
                    inconsistent.execute("BEGIN")
                    locked = inconsistent.execute(sql.SQL("SELECT checkpoint, reject_count FROM {} FOR UPDATE")
                                                  .format(table)).fetchone()
                    actual = inconsistent.execute(sql.SQL("SELECT line_id, disposition FROM {} ORDER BY line_id")
                                                  .format(dispositions)).fetchall()
                    incompatible = [(base + 1, "present_conforme_origine_incertaine"),
                                    (base + 3, "present_conforme"), (base + 4, "rejet_divergence")]
                    if locked != (True, 2) or actual != expected_rows or actual == incompatible:
                        raise RuntimeError("Incompatible retry fixture is invalid")
                    print("OK La répétition incompatible est refusée sous verrou", flush=True)
                    inconsistent.execute("COMMIT")
                expect(internal.execute(sql.SQL("SELECT checkpoint, reject_count FROM {}").format(table)).fetchone(),
                       (True, 2), "Le checkpoint et le compteur restent inchangés")
                c.command("AUTHORIZE_AFTER_CHECKPOINT", "CHECKPOINT_AUTHORIZED")
                c.command("WRITE_GATED", "CHECKPOINT_WRITE_DONE")
                expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 1,)).fetchone(),
                       ("synthetic_b",), "La ligne du lot incertain reste présente")
                expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s", (base + 2,)).fetchone(),
                       ("synthetic_next",), "Le lot suivant n'écrit qu'après finalisation")
                expect(control.execute("SELECT client_id, name FROM public.experimental_clients "
                                       "WHERE client_id IN (%s, %s) ORDER BY client_id", (base + 3, base + 4)).fetchall(),
                       [(base + 3, "synthetic_divergent_1"), (base + 4, "synthetic_divergent_2")],
                       "Les lignes divergentes restent inchangées")
                c.command("RELEASE", "RELEASED")
                a.resume()
                a.command("PING", "LOST")
                a.command("RECONNECT_STALE", "STALE_DENIED tuple_obsolete")
                print(f"Identifiants synthétiques : {base}, {base + 1}, {base + 2}, {base + 3}, {base + 4}", flush=True)
            finally:
                for item in workers:
                    item.close()
                internal.execute(sql.SQL("DROP TABLE {}").format(dispositions))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def run_lock_reacquisition_case():
    table_name = "spike01_workers_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    workers = []
    with internal_connect() as internal, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (execution text PRIMARY KEY, generation integer NOT NULL, "
                                 "attempt integer NOT NULL, session_token text, batch text, previous_resolution text)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} (execution, generation, attempt) VALUES "
                                     "('synthetic_execution', 1, 1)").format(table))
            a = Worker(table_name, "A", base, base + 1)
            workers.append(a)
            b = Worker(table_name, "B", base, base + 1)
            workers.append(b)
            a.command("TRY", "LOCKED")
            a.command("CLAIM", "AUTHORIZED")
            a.command("TRY", "ALREADY_HELD")
            b.command("TRY", "BUSY")
            a.command("RELEASE", "RELEASED")
            b.command("TRY", "LOCKED")
            b.command("RELEASE", "RELEASED")
            a.command("TRY", "LOCKED")
            expect(internal.execute(sql.SQL("SELECT generation, attempt, batch FROM {}").format(table)).fetchone(),
                   (1, 1, "batch_a"), "L'ancien tuple d'autorité est encore présent en base")
            a.command("WRITE", "DENIED")
            expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s", (base,)).fetchone(),
                   (0,), "L'ancienne autorisation ne produit aucun effet après reprise du verrou")
            a.command("RELEASE", "RELEASED")
            print(f"Identifiant synthétique vérifié absent : {base}", flush=True)
        finally:
            for item in workers:
                item.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


def main():
    print("CAS 1 — Réveil de A avec sa session et son lot autorisé", flush=True)
    run_case(False)
    print("CAS 2 — Réveil de A après fin de session et reprise de B", flush=True)
    run_case(True)
    print("CAS 3 — Reconnexion de A avant reprise, ancienne génération encore courante", flush=True)
    run_continuity_case(False)
    print("CAS 4 — Interruption de B avant transfert d'autorité", flush=True)
    run_continuity_case(True)
    print("CAS 5 — Confirmation du transfert de B perdue, puis reprise", flush=True)
    run_uncertain_transfer_case()
    print("CAS 6 — Confirmation du commit cible perdue, puis résolution", flush=True)
    run_uncertain_target_case()
    print("CAS 7 — Résolution bloquée par une valeur divergente", flush=True)
    run_divergent_case()
    print("CAS 8 — Perte du canal cible pendant la résolution", flush=True)
    run_unavailable_case()
    print("CAS 9 — Arrêt demandé après commit cible incertain", flush=True)
    run_stop_uncertain_case()
    print("CAS 10 — Finalisation atomique avant lot suivant", flush=True)
    run_checkpoint_case()
    print("CAS 11 — Acquisition répétée et reprise du verrou", flush=True)
    run_lock_reacquisition_case()
    print("Prototype intégré expérimental ; SPIKE-01 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 6 and sys.argv[1] == "--worker":
            worker(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5]))
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
