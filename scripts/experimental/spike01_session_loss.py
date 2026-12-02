#!/usr/bin/env python3
"""Controlled session termination experiment against the local fixture only."""

import secrets
import subprocess
import sys
import uuid

from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect


def terminate_backend(pid):
    # This separate admin connection is used only for the controlled injection.
    command = [
        "docker", "compose", "exec", "-T", "postgres-target", "psql", "-X",
        "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-U", "target_admin",
        "-d", "synapsia_target", "-c", f"SELECT pg_terminate_backend({pid}, 5000);",
    ]
    result = subprocess.run(command, capture_output=True, text=True,
                            timeout=TIMEOUT_SECONDS, check=True)
    expect(result.stdout.strip(), "t", "L'administrateur termine la session de A")


def main():
    base = secrets.randbelow(2**61) * 2 + 1
    name = "spike01_loss_" + uuid.uuid4().hex
    sessions = []
    try:
        for _ in range(3):
            sessions.append(Session())
        a, b, control = sessions
        pid_output = a.execute("SELECT pg_backend_pid();")
        if len(pid_output) != 1 or not pid_output[0].isdigit():
            raise RuntimeError(f"PID PostgreSQL inattendu : {pid_output!r}")
        pid = int(pid_output[0])
        expect(a.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "A acquiert le verrou sur sa session")
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "B ne peut pas prendre le verrou avant interruption")
        a.execute(f"INSERT INTO public.experimental_clients VALUES ({base}, '{name}_before');")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {base};"),
               [name + "_before"], "L'écriture de A avant interruption est visible")
        terminate_backend(pid)
        expect(control.execute(f"SELECT count(*) FROM pg_stat_activity WHERE pid = {pid};"), ["0"],
               "La session PostgreSQL de A a effectivement disparu")
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "B acquiert le verrou après la fin de la session de A")
        try:
            a.execute(f"INSERT INTO public.experimental_clients VALUES ({base + 1}, '{name}_stale');")
        except (BrokenPipeError, RuntimeError) as exc:
            # A timeout is not proof of failure; only an ended psql is sufficient.
            if a.proc.poll() is None:
                try:
                    a.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("Ancien client encore actif : résultat non établi") from exc
            if a.proc.returncode == 0:
                raise RuntimeError("Ancien client terminé sans erreur : résultat non établi") from exc
            print("OK L'ancienne session A ne peut plus exécuter d'écriture", flush=True)
        else:
            raise RuntimeError("L'écriture de l'ancienne session a semblé réussir")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {base + 1};"),
               ["0"], "Aucun effet tardif de A dans la cible")
        b.execute(f"INSERT INTO public.experimental_clients VALUES ({base + 1}, '{name}_after');")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {base + 1};"),
               [name + "_after"], "L'écriture de B sous verrou est visible")
        expect(b.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"], "B libère le verrou")
        print(f"Identifiants synthétiques conservés : {base}, {base + 1}")
        print("Résultat limité à la terminaison de session ; SPIKE-01 reste non qualifié.")
    finally:
        for session in sessions:
            session.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
