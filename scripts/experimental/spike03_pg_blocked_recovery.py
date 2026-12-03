#!/usr/bin/env python3
"""Force PostgreSQL contention between two artifact receipt recoveries."""

import argparse
import queue
import re
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike03_pg_publication_recovery import INTERRUPTED, child, count
from spike03_pg_receipt import DATA, DIGEST, register, verify, wait_blocked


def worker(root, table, role):
    destination = root / "artifact.json"
    if destination.read_bytes() != DATA:
        raise RuntimeError("artefact publié différent du résultat synthétique")
    with internal_connect() as connection:
        connection.execute("SET statement_timeout = '15s'")
        pid = connection.execute("SELECT pg_backend_pid()").fetchone()[0]
        connection.execute("BEGIN")
        print(f"READY {pid}", flush=True)
        if sys.stdin.readline().strip() != "GO":
            raise RuntimeError("barrière de démarrage interrompue")
        result = register(connection, table, "rev-2" if role == "second_incompatible" else "rev-1", DIGEST)
        if role == "second_incompatible":
            if result != "CONFLICT":
                raise RuntimeError("révision incompatible non refusée")
            connection.execute("ROLLBACK")
            print("CONFLICT", flush=True)
            return
        if role == "first":
            if result != "CREATED":
                raise RuntimeError("le premier reçu n'a pas été créé")
            print("PREPARED", flush=True)
            if sys.stdin.readline().strip() != "COMMIT":
                raise RuntimeError("barrière de commit interrompue")
        connection.execute("COMMIT")
        if verify(connection, table, destination)["duplicate_references"] != [1, 3]:
            raise RuntimeError("artefact incohérent")
        print(result, flush=True)


class Worker:
    def __init__(self, root, table_name, role):
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--root", str(root),
                                      "--table", table_name, "--role", role], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     encoding="utf-8", errors="replace", bufsize=1)
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.strip())
        self.lines.put("EOF")

    def receive(self):
        return self.lines.get(timeout=25)

    def send(self, command):
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        self.reader.join(timeout=10)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.stderr.close()


def pid_from(line):
    if not re.fullmatch(r"READY [0-9]+", line):
        raise RuntimeError("le processus de reprise n'est pas prêt : " + line)
    return int(line.split()[1])


def scenario(control, table, name, root, interrupt, incompatible=False):
    label = "révision concurrente incompatible" if incompatible else ("interruption avant commit" if interrupt else "commit de la première reprise")
    print("CAS — " + label, flush=True)
    root.mkdir()
    control.execute(sql.SQL("TRUNCATE {}").format(table))
    producer = child(root, name, "after_publish")
    expect(producer.returncode, INTERRUPTED, "Producteur initial interrompu après publication")
    expect((root / "artifact.json").read_bytes() == DATA, True, "Artefact synthétique publié intact")
    expect(count(control, table), 0, "Aucun reçu n'est encore validé")
    workers = []
    try:
        workers.append(Worker(root, name, "first"))
        workers.append(Worker(root, name, "second_incompatible" if incompatible else "second"))
        first_pid = pid_from(workers[0].receive())
        second_pid = pid_from(workers[1].receive())
        print("OK Les deux transactions de reprise sont prêtes", flush=True)
        workers[0].send("GO")
        expect(workers[0].receive(), "PREPARED", "La première reprise prépare le reçu sans commit")
        expect(count(control, table), 0, "Le reçu préparé reste invisible")
        workers[1].send("GO")
        wait_blocked(control, first_pid, second_pid)
        if interrupt:
            workers[0].proc.kill()
            workers[0].proc.wait(timeout=10)
            expect(workers[0].proc.returncode != 0, True, "La première reprise est interrompue avant commit")
        else:
            workers[0].send("COMMIT")
            expect(workers[0].receive(), "CREATED", "La première reprise valide le reçu")
            expect(workers[0].proc.wait(timeout=20), 0, "La première reprise termine sans erreur")
        expect(workers[1].receive(), "CONFLICT" if incompatible else ("CREATED" if interrupt else "IDENTICAL"),
               "La seconde reprise refuse la révision incompatible" if incompatible
               else "La seconde reprise crée ou retrouve le reçu selon la transaction précédente")
        expect(workers[1].proc.wait(timeout=20), 0, "La seconde reprise termine sans erreur")
        expect(count(control, table), 1, "Un seul reçu est persisté")
        expect(verify(control, table, root / "artifact.json")["duplicate_references"], [1, 3],
               "Le reçu et l'artefact restent cohérents")
    finally:
        for worker_process in workers:
            worker_process.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--table", help=argparse.SUPPRESS)
    parser.add_argument("--role", choices=["first", "second", "second_incompatible"], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.role:
        if not args.table or not re.fullmatch(r"spike03_pub_[0-9a-f]{32}", args.table):
            raise ValueError("table expérimentale invalide")
        worker(args.root, sql.Identifier(args.table), args.role)
        return
    name = "spike03_pub_" + uuid.uuid4().hex
    table = sql.Identifier(name)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-blocked-") as temporary, internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, revision text NOT NULL, digest text NOT NULL)").format(table))
        try:
            scenario(control, table, name, Path(temporary) / "commit", False)
            scenario(control, table, name, Path(temporary) / "interrupt", True)
            scenario(control, table, name, Path(temporary) / "incompatible", False, incompatible=True)
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(table))
    print("Reprises bloquées expérimentales ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
