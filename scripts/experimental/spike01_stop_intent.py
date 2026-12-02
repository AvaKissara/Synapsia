#!/usr/bin/env python3
"""Minimal durable-stop experiment, with controlled row-lock contention."""

import queue
import secrets
import subprocess
import sys
import threading
import uuid

from spike01_arbitration import InternalSession, wait_blocked
from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect
from spike01_stale_authority import internal


def race(table, row_id, stop_first, target, control):
    label = "arrêt avant engagement" if stop_first else "engagement avant arrêt"
    print("CAS — " + label, flush=True)
    a = InternalSession()
    b = None
    thread = None
    result_queue = queue.Queue()
    try:
        b = InternalSession()
        pid_a = int(a.execute("SELECT pg_backend_pid();")[0])
        pid_b = int(b.execute("SELECT pg_backend_pid();")[0])
        stop = f"UPDATE public.{table} SET stop_requested = true WHERE id = {row_id} RETURNING stop_requested;"
        engage = (f"UPDATE public.{table} SET engaged = true WHERE id = {row_id} "
                  "AND NOT stop_requested AND NOT engaged RETURNING engaged;")
        first, second = (stop, engage) if stop_first else (engage, stop)
        expect(a.execute("BEGIN; " + first), ["t"], "La première décision est prise sous verrou de ligne")

        def compete():
            try:
                result_queue.put((True, b.execute(second)))
            except Exception as exc:
                result_queue.put((False, str(exc)))

        thread = threading.Thread(target=compete, daemon=True)
        thread.start()
        wait_blocked(pid_b, pid_a)
        a.execute("COMMIT;")
        try:
            ok, result = result_queue.get(timeout=TIMEOUT_SECONDS)
        except queue.Empty as exc:
            raise RuntimeError("La décision concurrente n'a pas terminé") from exc
        if not ok:
            raise RuntimeError("Décision concurrente en erreur : " + result)
        expect(result, [] if stop_first else ["t"], "La seconde décision respecte l'ordre observé")
        expected = "t|f" if stop_first else "t|t"
        expect(internal(f"SELECT stop_requested, engaged FROM public.{table} WHERE id = {row_id};"),
               [expected], "L'intention d'arrêt est persistée avec l'état du lot")
        if not stop_first:
            target.execute(f"INSERT INTO public.experimental_clients VALUES ({row_id}, 'spike01_stop_committed');")
            expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {row_id};"),
                   ["spike01_stop_committed"], "Le lot déjà engagé produit son effet")
        else:
            expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
                   ["0"], "Le lot non engagé ne produit aucun effet")
        # Model completion of the current lot before attempting the next one.
        internal(f"UPDATE public.{table} SET engaged = false WHERE id = {row_id};")
        expect(internal(engage), [], "Un nouveau lot ne peut pas être engagé après l'arrêt")
        expect(internal(f"SELECT stop_requested, engaged FROM public.{table} WHERE id = {row_id};"),
               ["t|f"], "L'intention d'arrêt reste conservée après le contrôle")
    finally:
        a.close()
        if thread is not None:
            thread.join(timeout=5)
        if b is not None:
            b.close()


def main():
    table = "spike01_stop_" + uuid.uuid4().hex
    base = secrets.randbelow(2**61) * 2 + 1
    sessions = []
    created = False
    try:
        internal(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, "
                 "stop_requested boolean NOT NULL, engaged boolean NOT NULL); "
                 f"INSERT INTO public.{table} VALUES ({base}, false, false), ({base+1}, false, false);")
        created = True
        target = Session()
        sessions.append(target)
        control = Session()
        sessions.append(control)
        expect(target.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"], "Le verrou cible est détenu")
        race(table, base, True, target, control)
        race(table, base + 1, False, target, control)
        expect(target.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"], "Le verrou cible est libéré")
        print("Une ligne synthétique du lot engagé est conservée ; SPIKE-01 reste non qualifié.")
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
