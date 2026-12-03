#!/usr/bin/env python3
"""Synthetic artifact publication and PostgreSQL receipt recovery across process exits."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike03_pg_receipt import DATA, DIGEST, register, verify


INTERRUPTED = 73
STAGES = ("before_publish", "after_publish", "receipt_uncommitted", "receipt_committed", "receipt_reply_lost")


def producer(root, table, stage):
    pending = root / "artifact.pending"
    with pending.open("xb") as output:
        output.write(DATA)
    if stage == "before_publish":
        os._exit(INTERRUPTED)
    os.link(pending, root / "artifact.json")
    if stage == "after_publish":
        os._exit(INTERRUPTED)
    if stage == "receipt_reply_lost":
        proxy = Proxy(host="postgres-internal")
        connection = None
        try:
            password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
            connection = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                         user="synapsia_admin", password=password, sslmode="disable",
                                         connect_timeout=10, autocommit=True, cursor_factory=psycopg.ClientCursor)
            connection.execute("BEGIN")
            if register(connection, table, "rev-1", DIGEST) != "CREATED":
                raise RuntimeError("reçu initial inattendu")
            proxy.intercept_commit.set()
            try:
                connection.execute("COMMIT")
            except psycopg.Error:
                print("COMMIT_UNACKNOWLEDGED", flush=True)
            else:
                raise RuntimeError("confirmation de commit inattendue")
            if not proxy.commit_response_seen.wait(timeout=10):
                raise RuntimeError("réponse COMMIT non interceptée")
            print("COMMIT_INTERCEPTED", flush=True)
        finally:
            if connection is not None:
                connection.close()
            proxy.close()
        os._exit(INTERRUPTED)
    with internal_connect() as connection:
        connection.execute("BEGIN")
        if register(connection, table, "rev-1", DIGEST) != "CREATED":
            raise RuntimeError("reçu initial inattendu")
        if stage == "receipt_uncommitted":
            os._exit(INTERRUPTED)
        connection.execute("COMMIT")
    os._exit(INTERRUPTED)


def recover(root, table):
    destination = root / "artifact.json"
    if not destination.exists():
        pending = root / "artifact.pending"
        if pending.read_bytes() != DATA:
            raise RuntimeError("artefact préparé incompatible")
        os.link(pending, destination)
    # This fixed synthetic fixture is independently rebuilt by artifact('rev-1')
    # in spike03_pg_receipt. It is not a general production recovery procedure.
    if destination.read_bytes() != DATA:
        raise RuntimeError("artefact publié différent du résultat reconstruit")
    with internal_connect() as connection:
        connection.execute("SET statement_timeout = '10s'")
        connection.execute("BEGIN")
        outcome = register(connection, table, "rev-1", DIGEST)
        if outcome not in ("CREATED", "IDENTICAL"):
            raise RuntimeError("reçu incompatible")
        connection.execute("COMMIT")
        if verify(connection, table, destination)["duplicate_references"] != [1, 3]:
            raise RuntimeError("résultat de reprise incorrect")
    print(outcome, flush=True)


def child(root, table_name, mode):
    return subprocess.run([sys.executable, str(Path(__file__).resolve()), "--root", str(root),
                           "--table", table_name, "--mode", mode], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=30)


def count(control, table):
    return control.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]


def run_case(control, table, table_name, root, stage):
    print("CAS — Interruption à " + stage, flush=True)
    root.mkdir()
    control.execute(sql.SQL("TRUNCATE {}").format(table))
    process = child(root, table_name, stage)
    expect(process.returncode, INTERRUPTED, "Fin du producteur confirmée au point choisi")
    if stage == "receipt_reply_lost":
        expect(process.stdout.splitlines(), ["COMMIT_UNACKNOWLEDGED", "COMMIT_INTERCEPTED"],
               "Le producteur ne reçoit pas la réponse COMMIT interceptée")
    expect((root / "artifact.json").exists(), stage != "before_publish", "Présence du nom publié conforme à la frontière")
    expect(count(control, table), 1 if stage in ("receipt_committed", "receipt_reply_lost") else 0,
           "État du reçu indépendant conforme à la frontière")
    if stage in ("after_publish", "receipt_uncommitted"):
        try:
            verify(control, table, root / "artifact.json")
        except RuntimeError:
            print("OK Fichier sans reçu refusé avant reprise", flush=True)
        else:
            raise RuntimeError("fichier sans reçu accepté")
    resumed = child(root, table_name, "recover")
    if resumed.returncode != 0:
        raise RuntimeError("reprise non concluante : " + resumed.stderr.strip())
    expect(resumed.stdout.strip(), "IDENTICAL" if stage in ("receipt_committed", "receipt_reply_lost") else "CREATED",
           "Le nouveau processus retrouve ou enregistre le reçu")
    expect(count(control, table), 1, "Un seul reçu est durablement visible")
    expect(verify(control, table, root / "artifact.json")["duplicate_references"], [1, 3],
           "L'artefact publié vérifié retrouve les doublons attendus")
    repeated = child(root, table_name, "recover")
    expect((repeated.returncode, repeated.stdout.strip()), (0, "IDENTICAL"),
           "Une seconde reprise ne crée pas de nouveau reçu")
    (root / "artifact.json").write_bytes(b"corrupt")
    try:
        verify(control, table, root / "artifact.json")
    except RuntimeError:
        print("OK La modification de l'artefact après reprise est refusée", flush=True)
    else:
        raise RuntimeError("artefact modifié accepté")
    rejected = child(root, table_name, "recover")
    expect(rejected.returncode != 0, True, "La reprise ne réenregistre pas un artefact altéré")
    expect(count(control, table), 1, "Le reçu initial reste unique")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--table", help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=(*STAGES, "recover"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mode:
        if not args.table or not re.fullmatch(r"spike03_pub_[0-9a-f]{32}", args.table):
            raise ValueError("table expérimentale invalide")
        table = sql.Identifier(args.table)
        if args.mode == "recover":
            recover(args.root, table)
            return
        producer(args.root, table, args.mode)
    table_name = "spike03_pub_" + uuid.uuid4().hex
    table = sql.Identifier(table_name)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-pgpub-") as temporary, internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, revision text NOT NULL, digest text NOT NULL)").format(table))
        try:
            for stage in STAGES:
                run_case(control, table, table_name, Path(temporary) / stage, stage)
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(table))
    print("Publication et reprise expérimentales ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
