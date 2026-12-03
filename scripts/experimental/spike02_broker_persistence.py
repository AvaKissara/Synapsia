#!/usr/bin/env python3
"""Check confirmed persistent messages across a graceful RabbitMQ restart."""

import subprocess
import sys
import uuid

from spike01_stale_authority import internal
from spike02_broker_outage import command, wait_broker


def main():
    suffix = uuid.uuid4().hex
    table = "spike02_persistence_" + suffix
    first, second = uuid.uuid4().hex, uuid.uuid4().hex
    created = False
    restart_needed = False
    try:
        wait_broker()
        internal(f"CREATE TABLE public.{table} (event_id text PRIMARY KEY, state text NOT NULL); "
                 f"INSERT INTO public.{table} VALUES ('{first}', 'pending'), ('{second}', 'pending');")
        created = True
        print(f"Identifiant de fixture : {suffix}", flush=True)
        print("CAS 1 — Publications confirmées avant arrêt", flush=True)
        command("--profile", "tools", "run", "--rm", "--no-deps", "spike02-messaging",
                "/workspace/spike02_broker_persistence_inside.py", "prepare", suffix)
        restart_needed = True
        command("stop", "rabbitmq")
        print("CAS 2 — Redémarrage et vérification des messages", flush=True)
        command("start", "rabbitmq")
        wait_broker()
        restart_needed = False
        command("--profile", "tools", "run", "--rm", "--no-deps", "spike02-messaging",
                "/workspace/spike02_broker_persistence_inside.py", "verify", suffix)
        print("Persistance expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
    finally:
        if restart_needed:
            print("Restauration du broker expérimental…", flush=True)
            command("start", "rabbitmq")
            wait_broker()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
