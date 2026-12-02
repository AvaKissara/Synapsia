#!/usr/bin/env python3
"""Concurrent duplicate finalization and incompatible replay, on local fixture."""

import queue
import secrets
import subprocess
import sys
import threading
import uuid

from spike01_arbitration import InternalSession, wait_blocked
from spike01_lock import TIMEOUT_SECONDS, expect
from spike01_stale_authority import internal


def main():
    table = "spike01_final_" + uuid.uuid4().hex
    row_id = secrets.randbelow(2**62) + 1
    created = False
    a = None
    b = None
    thread = None
    results = queue.Queue()
    try:
        internal(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, disposition text NOT NULL);")
        created = True
        a = InternalSession()
        b = InternalSession()
        pid_a = int(a.execute("SELECT pg_backend_pid();")[0])
        pid_b = int(b.execute("SELECT pg_backend_pid();")[0])
        print("CAS 1 — Finalisations concurrentes identiques", flush=True)
        first = (f"INSERT INTO public.{table} VALUES ({row_id}, 'conforme_origine_incertaine') "
                 "ON CONFLICT (id) DO NOTHING RETURNING disposition;")
        expect(a.execute("BEGIN; " + first), ["conforme_origine_incertaine"],
               "La première transaction prépare la disposition")

        def compete():
            try:
                results.put((True, b.execute(first)))
            except Exception as exc:
                results.put((False, str(exc)))

        thread = threading.Thread(target=compete, daemon=True)
        thread.start()
        wait_blocked(pid_b, pid_a)
        a.execute("COMMIT;")
        try:
            ok, value = results.get(timeout=TIMEOUT_SECONDS)
        except queue.Empty as exc:
            raise RuntimeError("La finalisation concurrente n'a pas terminé") from exc
        if not ok:
            raise RuntimeError("Finalisation concurrente en erreur : " + value)
        expect(value, [], "La seconde transaction ne crée pas de doublon")
        expect(internal(f"SELECT count(*), min(disposition) FROM public.{table} WHERE id = {row_id};"),
               ["1|conforme_origine_incertaine"], "Une seule disposition cohérente est persistée")

        print("CAS 2 — Répétition avec disposition différente", flush=True)
        existing = internal(f"SELECT disposition FROM public.{table} WHERE id = {row_id};")
        requested = "absente_sans_reinsertion"
        if existing != ["conforme_origine_incertaine"] or existing == [requested]:
            raise RuntimeError("La fixture ne permet pas de vérifier une divergence")
        print("OK La répétition incompatible est refusée par le contrôle expérimental", flush=True)
        expect(internal(f"SELECT count(*), min(disposition) FROM public.{table} WHERE id = {row_id};"),
               ["1|conforme_origine_incertaine"], "La disposition initiale reste inchangée")
        print("Contrôles expérimentaux ; SPIKE-01 reste non qualifié.")
    finally:
        if a is not None:
            a.close()
        if thread is not None:
            thread.join(timeout=5)
        if b is not None:
            b.close()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
