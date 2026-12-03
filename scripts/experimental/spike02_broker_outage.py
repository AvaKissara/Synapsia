#!/usr/bin/env python3
"""Temporarily stop only this project's experimental RabbitMQ service."""

import subprocess
import sys
import time
import uuid

from spike01_stale_authority import internal


def command(*args):
    subprocess.run(["docker", "compose", *args], check=True, timeout=90)


def wait_broker():
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        result = subprocess.run(["docker", "compose", "exec", "-T", "rabbitmq", "rabbitmq-diagnostics", "-q", "ping"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        if result.returncode == 0:
            return
        time.sleep(2)
    raise RuntimeError("Le broker n'est pas redevenu disponible dans le délai")


def main():
    table = "spike02_broker_" + uuid.uuid4().hex
    event_id = uuid.uuid4().hex
    created = False
    restart_needed = False
    try:
        wait_broker()
        internal(f"CREATE TABLE public.{table} (event_id text PRIMARY KEY, state text NOT NULL, "
                 "publication_attempts integer NOT NULL, business_attempts integer NOT NULL); "
                 f"INSERT INTO public.{table} VALUES ('{event_id}', 'pending', 0, 0);")
        created = True
        restart_needed = True
        print("CAS 1 — Broker expérimental arrêté", flush=True)
        command("stop", "rabbitmq")
        command("--profile", "tools", "run", "--rm", "--no-deps", "spike02-messaging",
                "/workspace/spike02_broker_outage_inside.py", "unavailable", table, event_id)
        print("CAS 2 — Redémarrage et publication", flush=True)
        command("start", "rabbitmq")
        wait_broker()
        restart_needed = False
        command("--profile", "tools", "run", "--rm", "--no-deps", "spike02-messaging",
                "/workspace/spike02_broker_outage_inside.py", "available", table, event_id)
        print("Indisponibilité expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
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
