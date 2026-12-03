#!/usr/bin/env python3
"""Experimental SQLite receipt and conservative cleanup after process interruption."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from spike03_artifact_identity import Rejected, canonical, sha
from spike03_concurrent_publish import artifact
from spike03_published_integrity import consume


EXIT_INTERRUPTED = 73
EXPECTED = artifact("rev-1")


def db(root):
    connection = sqlite3.connect(root / "internal.sqlite")
    connection.execute("CREATE TABLE IF NOT EXISTS receipt (id TEXT PRIMARY KEY, revision TEXT NOT NULL, digest TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS producer (id TEXT PRIMARY KEY, state TEXT NOT NULL)")
    connection.commit()
    return connection


def register(root, revision, digest):
    with closing(db(root)) as connection, connection:
        connection.execute("INSERT OR IGNORE INTO receipt VALUES (?, ?, ?)", ("artifact-1", revision, digest))
        stored = connection.execute("SELECT revision, digest FROM receipt WHERE id = ?", ("artifact-1",)).fetchone()
        if stored != (revision, digest):
            raise Rejected("receipt_conflict")


def load(root, revision):
    with closing(db(root)) as connection, connection:
        stored = connection.execute("SELECT revision, digest FROM receipt WHERE id = ?", ("artifact-1",)).fetchone()
    if stored is None or stored[0] != revision:
        raise Rejected("receipt_missing_or_incompatible")
    data = (root / "artifact.json").read_bytes()
    if sha(data) != stored[1]:
        raise Rejected("artifact_digest")
    return consume(data)


def interrupted(root, stage):
    (root / "artifact.json").write_bytes(EXPECTED)
    (root / "A.pending").write_bytes(b"synthetic-pending")
    if stage == "after_receipt":
        register(root, "rev-1", sha(EXPECTED))
    os._exit(EXIT_INTERRUPTED)


def clean(root):
    with closing(db(root)) as connection, connection:
        row = connection.execute("SELECT state FROM producer WHERE id = ?", ("A",)).fetchone()
    if row != ("confirmed_stopped",):
        return "retained"
    (root / "A.pending").unlink()
    return "removed"


def child(root, mode):
    return subprocess.run([sys.executable, str(Path(__file__).resolve()), "--root", str(root), "--mode", mode],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)


def require(condition, label):
    if not condition:
        raise AssertionError(label)
    print("OK", label, flush=True)


def refused(fn, expected, label):
    try:
        fn()
    except Rejected as exc:
        require(str(exc) == expected, label)
        return
    raise AssertionError(label)


def scenario(root, stage):
    root.mkdir()
    with closing(db(root)) as connection, connection:
        connection.execute("INSERT INTO producer VALUES (?, ?)", ("A", "unknown"))
    (root / "B.pending").write_bytes(b"other")
    process = child(root, stage)
    require(process.returncode == EXIT_INTERRUPTED, "Fin du producteur de test confirmée")
    if stage == "before_receipt":
        refused(lambda: load(root, "rev-1"), "receipt_missing_or_incompatible", "Artefact sans reçu durable refusé")
        require((root / "artifact.json").read_bytes() == EXPECTED,
                "Reconstruction : le résultat publié correspond au résultat synthétique recalculé")
        register(root, "rev-1", sha(EXPECTED))
        require(load(root, "rev-1")["duplicate_references"] == [1, 3], "Reçu reconstruit pour les octets attendus")
    else:
        require(load(root, "rev-1")["duplicate_references"] == [1, 3], "Reçu validé retrouvé après interruption")
    register(root, "rev-1", sha(EXPECTED))
    refused(lambda: register(root, "rev-2", sha(EXPECTED)), "receipt_conflict", "Reçu incompatible refusé sans remplacement")
    refused(lambda: load(root, "rev-2"), "receipt_missing_or_incompatible", "Mauvaise révision refusée")
    changed = json.loads(EXPECTED)
    changed["result"]["duplicate_groups"]["A"] = [1]
    changed["result_sha256"] = sha(canonical(changed["result"]))
    (root / "artifact.json").write_bytes(canonical(changed))
    refused(lambda: load(root, "rev-1"), "artifact_digest", "L'empreinte en base détecte l'artefact modifié")
    (root / "artifact.json").write_bytes(EXPECTED)
    inspection = child(root, "clean")
    require(inspection.returncode == 0 and inspection.stdout.strip() == "retained" and (root / "A.pending").exists(),
            "Après redémarrage, état inconnu : fichier temporaire conservé")
    # The test parent actually waited for this child; this database update models
    # an externally verified decision, not an implemented production proof.
    with closing(db(root)) as connection, connection:
        connection.execute("UPDATE producer SET state = ? WHERE id = ?", ("confirmed_stopped", "A"))
    cleaned = child(root, "clean")
    require(cleaned.returncode == 0 and cleaned.stdout.strip() == "removed" and not (root / "A.pending").exists(),
            "Après confirmation simulée, seul le fichier identifié est supprimé")
    require((root / "B.pending").read_bytes() == b"other" and load(root, "rev-1")["duplicate_references"] == [1, 3],
            "Autre fichier temporaire et artefact publié conservés")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=["before_receipt", "after_receipt", "clean"], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mode == "clean":
        print(clean(args.root))
        return 0
    if args.mode:
        interrupted(args.root, args.mode)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-receipt-") as temporary:
        root = Path(temporary)
        for stage in ("before_receipt", "after_receipt"):
            print(f"CAS — Interruption {stage}", flush=True)
            scenario(root / stage, stage)
    print("Base et reprise synthétiques ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, Rejected, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
