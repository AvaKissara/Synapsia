#!/usr/bin/env python3
"""Concurrent recovery of one published synthetic artifact and PostgreSQL receipt."""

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
from spike03_pg_publication_recovery import INTERRUPTED, child, count, recover
from spike03_pg_receipt import verify


class RecoveryProcess:
    def __init__(self, root, table_name):
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--root", str(root),
                                      "--table", table_name, "--worker"], stdin=subprocess.PIPE,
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

    def go(self):
        self.proc.stdin.write("GO\n")
        self.proc.stdin.flush()

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        self.reader.join(timeout=10)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.stderr.close()


def scenario(control, table, table_name, root, stage):
    print("CAS — Deux reprises après " + stage, flush=True)
    root.mkdir()
    control.execute(sql.SQL("TRUNCATE {}").format(table))
    producer = child(root, table_name, stage)
    expect(producer.returncode, INTERRUPTED, "Fin du producteur initial confirmée")
    if stage == "receipt_reply_lost":
        expect(producer.stdout.splitlines(), ["COMMIT_UNACKNOWLEDGED", "COMMIT_INTERCEPTED"],
               "La confirmation du commit a été interceptée")
    expect((root / "artifact.json").exists(), True, "L'artefact initial est publié")
    expect(count(control, table), 1 if stage == "receipt_reply_lost" else 0,
           "État initial du reçu vérifié indépendamment")
    workers = []
    try:
        workers.append(RecoveryProcess(root, table_name))
        workers.append(RecoveryProcess(root, table_name))
        expect([worker.receive() for worker in workers], ["READY", "READY"],
               "Les deux processus de reprise attendent la barrière")
        for worker in workers:
            worker.go()
        outcomes = [worker.receive() for worker in workers]
        for worker in workers:
            expect(worker.proc.wait(timeout=20), 0, "Le processus de reprise termine sans erreur")
        expected = ["IDENTICAL", "IDENTICAL"] if stage == "receipt_reply_lost" else ["CREATED", "IDENTICAL"]
        expect(sorted(outcomes), sorted(expected), "Les reprises retrouvent ou créent un seul reçu")
        expect(count(control, table), 1, "Un seul reçu est persisté")
        expect(verify(control, table, root / "artifact.json")["duplicate_references"], [1, 3],
               "Le reçu et l'artefact indépendant sont cohérents")
    finally:
        for worker in workers:
            worker.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--table", help=argparse.SUPPRESS)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        if not args.table or not re.fullmatch(r"spike03_pub_[0-9a-f]{32}", args.table):
            raise ValueError("table expérimentale invalide")
        print("READY", flush=True)
        if sys.stdin.readline().strip() != "GO":
            raise RuntimeError("barrière interrompue")
        recover(args.root, sql.Identifier(args.table))
        return
    name = "spike03_pub_" + uuid.uuid4().hex
    table = sql.Identifier(name)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-concurrent-") as temporary, internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, revision text NOT NULL, digest text NOT NULL)").format(table))
        try:
            for stage in ("receipt_reply_lost", "after_publish"):
                scenario(control, table, name, Path(temporary) / stage, stage)
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(table))
    print("Reprises concurrentes expérimentales ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
