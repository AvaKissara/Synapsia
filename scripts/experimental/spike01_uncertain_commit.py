#!/usr/bin/env python3
"""Crash a synthetic worker after a confirmed commit and before checkpoint."""

import queue
import secrets
import subprocess
import sys
import threading
import uuid

from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect
from spike01_stale_authority import internal


def worker(row_id, name):
    session = Session()
    try:
        expect(session.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "Le worker détient le verrou cible")
        session.execute(f"BEGIN; INSERT INTO public.experimental_clients VALUES ({row_id}, '{name}'); COMMIT;")
        print("COMMIT_OBSERVED", flush=True)
        # The coordinator kills this process while it is blocked at this barrier.
        sys.stdin.readline()
        raise RuntimeError("La barrière devait être interrompue")
    finally:
        session.close()


def read_output(process, output):
    for line in process.stdout:
        output.put(line.rstrip("\r\n"))
    output.put(None)


def wait_for(output, marker):
    while True:
        try:
            line = output.get(timeout=TIMEOUT_SECONDS)
        except queue.Empty as exc:
            raise RuntimeError(f"Délai dépassé en attendant {marker}") from exc
        if line is None:
            raise RuntimeError(f"Worker terminé avant {marker}")
        print("Worker:", line, flush=True)
        if line == marker:
            return


def main():
    table = "spike01_intent_" + uuid.uuid4().hex
    name = "spike01_commit_" + uuid.uuid4().hex
    row_id = secrets.randbelow(2**62) + 1
    sessions = []
    process = None
    created = False
    try:
        internal(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, expected_name text NOT NULL, "
                 "checkpoint text); "
                 f"INSERT INTO public.{table} VALUES ({row_id}, '{name}', NULL);")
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
        wait_for(output, "COMMIT_OBSERVED")
        process.kill()
        process.wait(timeout=TIMEOUT_SECONDS)
        print("OK Worker interrompu après confirmation du commit, avant checkpoint", flush=True)
        expect(internal(f"SELECT count(*) FROM public.{table} WHERE id = {row_id} AND checkpoint IS NULL;"),
               ["1"], "Le checkpoint interne est toujours absent")
        # Wait a bounded time for the child psql to notice its parent's death.
        # Timeout fails closed; it never forces release of the original session.
        expect(recovery.execute(f"SET statement_timeout = '10s'; SELECT pg_advisory_lock({LOCK_KEY});"), [],
               "La reprise acquiert le verrou avant résolution")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {row_id};"),
               [name], "La ligne cible est présente et conforme")
        expect(internal(f"UPDATE public.{table} SET checkpoint = 'conforme_origine_incertaine' "
                        f"WHERE id = {row_id} AND checkpoint IS NULL RETURNING checkpoint;"),
               ["conforme_origine_incertaine"], "La résolution conserve une attribution incertaine")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
               ["1"], "Une seule ligne est présente sans rejeu de l'insertion")
        expect(recovery.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "La reprise libère le verrou")
        print(f"Identifiant synthétique conservé : {row_id}")
        print("Résultat limité au commit confirmé avant interruption ; SPIKE-01 reste non qualifié.")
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
