#!/usr/bin/env python3
"""Interrupt a worker with an open, uncommitted target transaction."""

import queue
import secrets
import subprocess
import sys
import threading
import uuid

from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect
from spike01_stale_authority import internal
from spike01_uncertain_commit import read_output, wait_for


def worker(row_id, name):
    session = Session()
    try:
        expect(session.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "Le worker détient le verrou cible")
        session.execute(f"BEGIN; INSERT INTO public.experimental_clients VALUES ({row_id}, '{name}');")
        print("INSERT_UNCOMMITTED", flush=True)
        # No COMMIT is sent: the coordinator kills the worker at this barrier.
        sys.stdin.readline()
        raise RuntimeError("La barrière devait être interrompue")
    finally:
        session.close()


def main():
    table = "spike01_intent_" + uuid.uuid4().hex
    name = "spike01_uncommitted_" + uuid.uuid4().hex
    row_id = secrets.randbelow(2**62) + 1
    sessions = []
    process = None
    created = False
    try:
        internal(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, checkpoint text); "
                 f"INSERT INTO public.{table} VALUES ({row_id}, NULL);")
        created = True
        expect(internal(f"SELECT count(*) FROM public.{table} WHERE id = {row_id} AND checkpoint IS NULL;"),
               ["1"], "L'intention est durable avant écriture et le checkpoint absent")
        control = Session()
        sessions.append(control)
        recovery = Session()
        sessions.append(recovery)
        process = subprocess.Popen(
            [sys.executable, __file__, "--worker", str(row_id), name],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        output = queue.Queue()
        threading.Thread(target=read_output, args=(process, output), daemon=True).start()
        wait_for(output, "INSERT_UNCOMMITTED")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
               ["0"], "La ligne non validée est invisible depuis la session de contrôle")
        process.kill()
        process.wait(timeout=TIMEOUT_SECONDS)
        print("OK Worker interrompu avant commit", flush=True)
        expect(internal(f"SELECT count(*) FROM public.{table} WHERE id = {row_id} AND checkpoint IS NULL;"),
               ["1"], "Le checkpoint interne est toujours absent")
        expect(recovery.execute(f"SET statement_timeout = '10s'; SELECT pg_advisory_lock({LOCK_KEY});"), [],
               "La reprise acquiert le verrou avant résolution")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
               ["0"], "La ligne est absente après fermeture de la transaction")
        expect(recovery.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "La reprise libère le verrou")
        print(f"Identifiant synthétique vérifié absent : {row_id}")
        print("Aucune réinsertion effectuée ; SPIKE-01 reste non qualifié.")
    finally:
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=TIMEOUT_SECONDS)
            process.stdin.close()
            process.stdout.close()
        for session in sessions:
            session.close()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 4 and sys.argv[1] == "--worker":
            worker(int(sys.argv[2]), sys.argv[3])
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
