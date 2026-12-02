#!/usr/bin/env python3
"""Blocked target session and limited-writer privilege experiment."""

import queue
import subprocess
import sys
import threading

from spike01_lock import LOCK_KEY, Session, expect
from spike01_session_loss import terminate_backend


class TargetAdmin(Session):
    def __init__(self):
        self.proc = subprocess.Popen(
            ["docker", "compose", "exec", "-T", "postgres-target", "psql", "-X", "-q", "-A", "-t",
             "-v", "ON_ERROR_STOP=1", "-U", "target_admin", "-d", "synapsia_target"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()


def main():
    sessions = []
    try:
        for cls in (Session, Session, TargetAdmin, Session):
            sessions.append(cls())
        blocked, replacement, admin, limited = sessions
        pid_output = blocked.execute("SELECT pg_backend_pid();")
        admin_pid_output = admin.execute("SELECT pg_backend_pid();")
        if (len(pid_output) != 1 or not pid_output[0].isdigit() or
                len(admin_pid_output) != 1 or not admin_pid_output[0].isdigit()):
            raise RuntimeError("PID PostgreSQL inattendu")
        blocked_pid = int(pid_output[0])
        admin_pid = int(admin_pid_output[0])
        print("CAS 1 — Session qui conserve le verrou", flush=True)
        expect(blocked.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "La session initiale prend le verrou")
        expect(replacement.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "La reprise reste bloquée tant que la session détient le verrou")

        print("CAS 2 — Droits limités et intervention distincte", flush=True)
        try:
            limited.execute(f"SELECT pg_terminate_backend({admin_pid});")
        except RuntimeError as exc:
            if "permission denied" not in str(exc).lower():
                raise RuntimeError(f"Refus administratif non identifié : {exc}") from exc
            print("OK Le compte métier ne peut pas terminer la session administrateur", flush=True)
        else:
            raise RuntimeError("La tentative de terminaison de la session administrateur n'a pas été refusée")
        expect(admin.execute("SELECT 1;"), ["1"], "La session administrateur de contrôle reste active")
        expect(replacement.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "Le verrou n'a pas été libéré par la tentative du compte métier")
        terminate_backend(blocked_pid)
        expect(admin.execute(f"SELECT count(*) FROM pg_stat_activity WHERE pid = {blocked_pid};"), ["0"],
               "La fin de la session initiale est confirmée")
        expect(replacement.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "La reprise peut ensuite acquérir le verrou")
        expect(replacement.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "La reprise libère le verrou")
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
