#!/usr/bin/env python3
"""Controlled PostgreSQL row-lock races for a minimal admission model."""

import queue
import secrets
import subprocess
import sys
import threading
import time
import uuid

from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect
from spike01_stale_authority import internal


class InternalSession(Session):
    def __init__(self):
        self.proc = subprocess.Popen(
            ["docker", "compose", "exec", "-T", "postgres-internal", "psql", "-X", "-q", "-A", "-t",
             "-v", "ON_ERROR_STOP=1", "-U", "synapsia_admin", "-d", "synapsia_internal"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()


def wait_blocked(pid, blocker):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = internal(f"SELECT {blocker} = ANY(pg_blocking_pids({pid}));")
        if result == ["t"]:
            print("OK La transaction concurrente attend le verrou de la première", flush=True)
            return
        time.sleep(0.1)
    raise RuntimeError("La transaction concurrente n'a pas été observée en attente")


def run_case(table, first_state, second_state, row_id, target, control):
    print(f"CAS — {first_state} avant {second_state}", flush=True)
    a = InternalSession()
    b = None
    outcome = queue.Queue()
    thread = None
    try:
        b = InternalSession()
        pid_a = int(a.execute("SELECT pg_backend_pid();")[0])
        pid_b = int(b.execute("SELECT pg_backend_pid();")[0])
        expect(a.execute(f"BEGIN; UPDATE public.{table} SET state = '{first_state}' "
                         f"WHERE id = {row_id} AND state = 'ready' RETURNING state;"),
               [first_state], "La première transaction décide et conserve le verrou de ligne")

        def compete():
            try:
                outcome.put((True, b.execute(f"UPDATE public.{table} SET state = '{second_state}' "
                                               f"WHERE id = {row_id} AND state = 'ready' RETURNING state;")))
            except Exception as exc:
                outcome.put((False, str(exc)))

        thread = threading.Thread(target=compete, daemon=True)
        thread.start()
        wait_blocked(pid_b, pid_a)
        a.execute("COMMIT;")
        try:
            ok, result = outcome.get(timeout=TIMEOUT_SECONDS)
        except queue.Empty as exc:
            raise RuntimeError("La transaction concurrente n'a pas terminé") from exc
        if not ok:
            raise RuntimeError("Transaction concurrente en erreur : " + result)
        expect(result, [], "La seconde décision ne peut pas utiliser l'état initial")
        expect(internal(f"SELECT state FROM public.{table} WHERE id = {row_id};"), [first_state],
               "La décision enregistrée correspond à la première transaction")
        if first_state == "engaged":
            target.execute(f"INSERT INTO public.experimental_clients VALUES ({row_id}, 'spike01_arbitration');")
            expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {row_id};"),
                   ["spike01_arbitration"], "L'écriture autorisée est visible dans la cible")
        else:
            expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
                   ["0"], "Aucune écriture cible après la décision prioritaire")
    finally:
        a.close()
        if thread is not None:
            thread.join(timeout=5)
        if b is not None:
            b.close()


def main():
    table = "spike01_arbitration_" + uuid.uuid4().hex
    base = secrets.randbelow(2**60) * 4 + 1
    sessions = []
    created = False
    try:
        internal(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, state text NOT NULL); "
                 f"INSERT INTO public.{table} VALUES ({base}, 'ready'), ({base+1}, 'ready'), "
                 f"({base+2}, 'ready'), ({base+3}, 'ready');")
        created = True
        target = Session()
        sessions.append(target)
        control = Session()
        sessions.append(control)
        expect(target.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "Le protocole expérimental détient le verrou cible")
        for offset, first, second in [(0, "stopped", "engaged"), (1, "engaged", "stopped"),
                                      (2, "revoked", "engaged"), (3, "engaged", "revoked")]:
            run_case(table, first, second, base + offset, target, control)
        expect(target.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"], "Le verrou cible est libéré")
        print("Arbitrage minimal testé ; les écritures synthétiques des engagements restent en cible.")
        print("Les courses du protocole complet restent à qualifier.")
    finally:
        for session in sessions:
            session.close()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
