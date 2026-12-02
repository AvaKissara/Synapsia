#!/usr/bin/env python3
"""Verify target advisory session lock across commit and rollback."""

import secrets
import subprocess
import sys
import uuid

from spike01_lock import LOCK_KEY, Session, expect


def main():
    base = secrets.randbelow(2**61) * 2 + 1
    name = "spike01_tx_" + uuid.uuid4().hex
    sessions = []
    try:
        for _ in range(3):
            sessions.append(Session())
        owner, contender, control = sessions
        expect(owner.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "La session propriétaire acquiert le verrou")

        print("CAS 1 — Verrou après commit", flush=True)
        owner.execute(f"BEGIN; INSERT INTO public.experimental_clients VALUES ({base}, '{name}_commit'); COMMIT;")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {base};"),
               [name + "_commit"], "L'écriture validée est visible")
        expect(contender.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "Le commit ne libère pas le verrou de session")

        print("CAS 2 — Verrou après rollback", flush=True)
        owner.execute(f"BEGIN; INSERT INTO public.experimental_clients VALUES ({base + 1}, '{name}_rollback'); ROLLBACK;")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {base + 1};"),
               ["0"], "L'écriture annulée est absente")
        expect(contender.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "Le rollback ne libère pas le verrou de session")

        expect(owner.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "La session propriétaire libère explicitement le verrou")
        expect(contender.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "La seconde session peut acquérir le verrou après libération")
        expect(contender.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "La seconde session libère le verrou")
        print(f"Identifiant validé conservé : {base} ; identifiant annulé absent : {base + 1}")
        print("Verrou PostgreSQL de session testé avec psql ; SPIKE-01 reste non qualifié.")
    finally:
        for session in sessions:
            session.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
