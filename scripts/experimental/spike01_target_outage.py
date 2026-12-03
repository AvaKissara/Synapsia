#!/usr/bin/env python3
"""Stop and restart only the project's experimental PostgreSQL target."""

import secrets
import subprocess
import sys
import time
import uuid

from spike01_stale_authority import internal


def command(*args):
    subprocess.run(["docker", "compose", *args], check=True, timeout=90)


def wait_target():
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = subprocess.run(["docker", "compose", "exec", "-T", "postgres-target", "pg_isready",
                                 "-U", "target_admin", "-d", "synapsia_target"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if result.returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("La cible n'est pas redevenue disponible dans le délai")


def main():
    table = "spike01_outage_" + uuid.uuid4().hex
    row_id = secrets.randbelow(2**62) + 1
    created = False
    restart_needed = False
    try:
        # Refuse to alter a target that was not already running and ready.
        wait_target()
        internal(f"CREATE TABLE public.{table} (reserved boolean NOT NULL, generation integer NOT NULL, "
                 "resolution text NOT NULL); INSERT INTO public." + table + " VALUES (true, 1, 'pending');")
        created = True
        restart_needed = True
        print("CAS 1 — Cible expérimentale arrêtée", flush=True)
        command("stop", "postgres-target")
        command("--profile", "tools", "run", "--rm", "--no-deps", "spike01-recovery",
                "/workspace/spike01_target_outage_inside.py", "unavailable", table, str(row_id))
        print("CAS 2 — Redémarrage et résolution", flush=True)
        command("start", "postgres-target")
        wait_target()
        restart_needed = False
        command("--profile", "tools", "run", "--rm", "--no-deps", "spike01-recovery",
                "/workspace/spike01_target_outage_inside.py", "available", table, str(row_id))
        print(f"Identifiant synthétique conservé : {row_id}")
        print("Indisponibilité expérimentale ; SPIKE-01 reste non qualifié.")
    finally:
        if restart_needed:
            print("Restauration du service cible expérimental…", flush=True)
            command("start", "postgres-target")
            wait_target()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
