#!/usr/bin/env python3
"""Two-pass experiment using one verified immutable in-memory byte snapshot."""

import csv
import io
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from spike03_artifact_identity import Rejected, canonical, sha


ORIGINAL = b"key,date\n A ,2026-01-01\nB,2026-01-02\nA,invalid-date\n"
MODIFIED = b"key,date\n X ,2026-01-01\nB,2026-01-02\nX,invalid-date\n"


def capture(source, expected):
    # One immutable bytes object is retained; no later pass reopens the source.
    data = source.read_bytes()
    if sha(data) != expected:
        raise Rejected("snapshot_identity")
    return data


def parse(snapshot, expected):
    if sha(snapshot) != expected:
        raise Rejected("snapshot_identity")
    # Fixed experimental dialect; this is not the complete validating reader.
    reader = csv.reader(io.StringIO(snapshot.decode("utf-8-sig"), newline=""), strict=True)
    rows = list(reader)
    if not rows or rows[0] != ["key", "date"] or any(len(row) != 2 for row in rows[1:]):
        raise Rejected("invalid_fixture")
    return rows[1:]


def first_pass(snapshot, identity):
    groups = defaultdict(list)
    for number, (key, _date) in enumerate(parse(snapshot, identity["source_sha256"]), 1):
        groups[key.strip()].append(number)
    duplicates = {key: numbers for key, numbers in sorted(groups.items()) if len(numbers) > 1}
    result = {"duplicate_groups": duplicates}
    return {"identity": dict(identity), "result": result, "result_sha256": sha(canonical(result))}


def second_pass(snapshot, identity, artifact):
    if artifact.get("identity") != identity or sha(canonical(artifact.get("result"))) != artifact.get("result_sha256"):
        raise Rejected("artifact_identity")
    rows = parse(snapshot, identity["source_sha256"])
    references = sorted(number for numbers in artifact["result"]["duplicate_groups"].values() for number in numbers)
    return {"rows": rows, "duplicate_references": references}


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


def main():
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-snapshot-") as temporary:
        source = Path(temporary) / "source.csv"
        source.write_bytes(ORIGINAL)
        identity = {"source_sha256": sha(ORIGINAL), "file_version": "source-1", "revision": "rev-1",
                    "delimiter": ",", "engine": "experimental-1"}
        snapshot = capture(source, identity["source_sha256"])
        require(isinstance(snapshot, bytes) and snapshot == ORIGINAL, "Capture initiale vérifiée")
        artifact = first_pass(snapshot, identity)
        require(artifact["result"]["duplicate_groups"] == {"A": [1, 3]},
                "Première passe : doublons globaux, y compris la ligne à date invalide")
        source.write_bytes(MODIFIED)
        require(len(ORIGINAL) == len(MODIFIED) and sha(source.read_bytes()) != identity["source_sha256"],
                "Source d'origine modifiée à taille identique entre les passes")
        result = second_pass(snapshot, identity, artifact)
        require(result["rows"] == [[" A ", "2026-01-01"], ["B", "2026-01-02"], ["A", "invalid-date"]]
                and result["duplicate_references"] == [1, 3],
                "Seconde passe : mêmes valeurs et références issues de la capture initiale")
        refused(lambda: capture(source, identity["source_sha256"]), "snapshot_identity",
                "Une nouvelle capture de la source modifiée est refusée")
        refused(lambda: second_pass(MODIFIED, identity, artifact), "snapshot_identity",
                "Une capture altérée est refusée avant la seconde passe")
        changed_identity = dict(identity, revision="rev-2")
        refused(lambda: second_pass(snapshot, changed_identity, artifact), "artifact_identity",
                "Un artefact d'une autre révision est refusé")
        altered = json.loads(json.dumps(artifact))
        altered["result"]["duplicate_groups"]["A"] = [1]
        refused(lambda: second_pass(snapshot, identity, altered), "artifact_identity",
                "Un artefact altéré est refusé")
        require(second_pass(snapshot, identity, artifact) == result, "La répétition utilise les mêmes données capturées")
    print("Capture en mémoire expérimentale ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, UnicodeError, csv.Error, AssertionError, Rejected) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
