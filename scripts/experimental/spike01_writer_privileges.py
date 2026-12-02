#!/usr/bin/env python3
"""Observe writer privileges and same-role session termination on the fixture."""

import subprocess
import sys

from spike01_blocked_session import TargetAdmin
from spike01_lock import LOCK_KEY, Session, expect


def main():
    sessions = []
    try:
        for cls in (Session, Session, Session, TargetAdmin):
            sessions.append(cls())
        owner, peer, replacement, admin = sessions
        pid_output = owner.execute("SELECT pg_backend_pid();")
        if len(pid_output) != 1 or not pid_output[0].isdigit():
            raise RuntimeError(f"PID PostgreSQL inattendu : {pid_output!r}")
        pid = int(pid_output[0])

        print("CAS 1 — Privilèges déclarés sur la table cible", flush=True)
        privileges = peer.execute(
            "SELECT has_table_privilege(current_user, 'public.experimental_clients', 'SELECT'), "
            "has_table_privilege(current_user, 'public.experimental_clients', 'INSERT'), "
            "has_table_privilege(current_user, 'public.experimental_clients', 'UPDATE'), "
            "has_table_privilege(current_user, 'public.experimental_clients', 'DELETE');"
        )
        expect(privileges, ["t|t|f|f"], "SELECT et INSERT permis ; UPDATE et DELETE refusés")

        print("CAS 2 — Terminaison d'une session du même rôle", flush=True)
        expect(owner.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "La première session métier détient le verrou")
        expect(replacement.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "Une autre session ne peut pas prendre ce verrou")
        expect(peer.execute(f"SELECT pg_terminate_backend({pid}, 5000);"), ["t"],
               "La seconde session métier peut terminer la première du même rôle")
        expect(admin.execute(f"SELECT count(*) FROM pg_stat_activity WHERE pid = {pid};"), ["0"],
               "La session initiale a effectivement disparu")
        expect(replacement.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "Le verrou devient disponible après la fin de cette session")
        expect(replacement.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "Le verrou est libéré en fin de contrôle")
        print("Aucune écriture métier exécutée ; SPIKE-01 reste non qualifié.")
    finally:
        for session in sessions:
            session.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
