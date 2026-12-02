#!/usr/bin/env python3
"""Suspend a worker process across a forced target-session termination."""

import os
import queue
import secrets
import signal
import subprocess
import sys
import threading
import uuid

from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect
from spike01_session_loss import terminate_backend


def worker(row_id, name):
    session = Session()
    try:
        pid = session.execute("SELECT pg_backend_pid();")
        if len(pid) != 1 or not pid[0].isdigit():
            raise RuntimeError(f"PID PostgreSQL inattendu : {pid!r}")
        expect(session.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "Worker A acquiert le verrou")
        print("READY " + pid[0], flush=True)
        if sys.stdin.readline().strip() != "WRITE":
            raise RuntimeError("Barrière du worker interrompue")
        try:
            session.execute(f"INSERT INTO public.experimental_clients VALUES ({row_id}, '{name}_stale');")
        except (BrokenPipeError, RuntimeError) as exc:
            if session.proc.poll() is None:
                try:
                    session.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("Ancien client encore actif : résultat non établi") from exc
            if session.proc.returncode == 0:
                raise RuntimeError("Ancien client terminé sans erreur : résultat non établi") from exc
            print("STALE_SESSION_REJECTED", flush=True)
        else:
            raise RuntimeError("Écriture de A apparemment réussie après reprise de B")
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
        print("A:", line, flush=True)
        if line.startswith(marker):
            return line


def main():
    if not hasattr(signal, "SIGSTOP"):
        raise RuntimeError("Ce scénario nécessite Linux et les signaux SIGSTOP/SIGCONT")
    row_id = secrets.randbelow(2**62) + 1
    name = "spike01_wakeup_" + uuid.uuid4().hex
    sessions = []
    process = None
    try:
        b = Session()
        sessions.append(b)
        control = Session()
        sessions.append(control)
        process = subprocess.Popen(
            [sys.executable, __file__, "--worker", str(row_id), name],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        output = queue.Queue()
        threading.Thread(target=read_output, args=(process, output), daemon=True).start()
        ready = wait_for(output, "READY ")
        pid_text = ready.removeprefix("READY ")
        if not pid_text.isdigit():
            raise RuntimeError("PID de session A invalide")
        pid = int(pid_text)
        os.kill(process.pid, signal.SIGSTOP)
        # waitpid with WUNTRACED confirms the OS has actually suspended A.
        _, state = os.waitpid(process.pid, os.WUNTRACED)
        if not os.WIFSTOPPED(state):
            raise RuntimeError("La suspension du worker A n'a pas été confirmée")
        print("OK Worker A suspendu par le système", flush=True)
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "B ne prend pas le verrou pendant que la session de A existe")
        terminate_backend(pid)
        expect(control.execute(f"SELECT count(*) FROM pg_stat_activity WHERE pid = {pid};"), ["0"],
               "La session cible de A a effectivement disparu")
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "B prend le verrou après la fin de la session de A")
        os.kill(process.pid, signal.SIGCONT)
        process.stdin.write("WRITE\n")
        process.stdin.flush()
        wait_for(output, "STALE_SESSION_REJECTED")
        if process.wait(timeout=TIMEOUT_SECONDS) != 0:
            raise RuntimeError("Le worker A a terminé en erreur")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
               ["0"], "Aucun effet tardif de A dans la cible")
        b.execute(f"INSERT INTO public.experimental_clients VALUES ({row_id}, '{name}_b');")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {row_id};"),
               [name + "_b"], "L'écriture de B sous verrou est visible")
        expect(b.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"], "B libère le verrou")
        print(f"Identifiant synthétique conservé : {row_id}")
        print("Résultat limité au réveil sans reconnexion ; SPIKE-01 reste non qualifié.")
    finally:
        if process is not None:
            if process.poll() is None:
                os.kill(process.pid, signal.SIGCONT)
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            process.stdin.close()
            process.stdout.close()
        for session in sessions:
            session.close()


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
