#!/usr/bin/env python3
"""Synthetic, single-process experiment for source identity and artifact reuse."""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from spike03_csv_candidate import read_csv


class Rejected(Exception):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def capture(source, expected_hash):
    data = source.read_bytes()
    if sha(data) != expected_hash:
        raise Rejected("source_changed")
    return data


def build_artifact(directory, metadata, data, interrupt=False):
    # Snapshot is derived from exactly the captured bytes and is private to this experiment.
    snapshot = directory / "snapshot.csv"
    snapshot.write_bytes(data)
    result = read_csv(snapshot, metadata["delimiter"])
    payload = {"headers": result["headers"], "records": result["records"]}
    envelope = {"format": 1, "metadata": metadata, "payload": payload,
                "payload_sha256": sha(canonical(payload)), "complete": True}
    pending = directory / "artifact.pending"
    pending.write_bytes(canonical(envelope))
    if interrupt:
        return
    os.replace(pending, directory / "artifact.json")


def load_artifact(directory, metadata, source):
    capture(source, metadata["file_sha256"])
    try:
        envelope = json.loads((directory / "artifact.json").read_bytes())
        if (envelope["format"] != 1 or envelope["complete"] is not True
                or envelope["metadata"] != metadata
                or sha(canonical(envelope["payload"])) != envelope["payload_sha256"]):
            raise Rejected("invalid_artifact")
        return envelope["payload"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Rejected("invalid_artifact") from exc


def require(condition, label):
    if not condition:
        raise AssertionError(label)
    print("OK", label, flush=True)


def refused(fn, label):
    try:
        fn()
    except Rejected:
        print("OK", label, flush=True)
        return
    raise AssertionError(label)


def main():
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-") as temporary:
        directory = Path(temporary)
        source = directory / "source.csv"
        original = b"key,date\nA,2026-01-01\n"
        source.write_bytes(original)
        metadata = {"file_version": "fixture-v1", "file_sha256": sha(original), "revision": "rev-1",
                    "delimiter": ",", "encoding": "utf-8-sig", "engine": "csv-candidate-1"}
        data = capture(source, metadata["file_sha256"])
        require(data == original, "Empreinte de la source initiale vérifiée")
        source.write_bytes(b"key,date\nB,2026-01-01\n")
        build_artifact(directory, metadata, data, interrupt=True)
        require(not (directory / "artifact.json").exists(), "Interruption avant publication : aucun artefact complet")
        refused(lambda: load_artifact(directory, metadata, source), "Source modifiée refusée avant réutilisation")
        source.write_bytes(original)
        refused(lambda: load_artifact(directory, metadata, source), "Artefact partiel non réutilisé")
        build_artifact(directory, metadata, data)
        payload = load_artifact(directory, metadata, source)
        require(payload["records"] == [{"logical_number": 1, "values": ["A", "2026-01-01"]}],
                "Reconstruction puis lecture du contenu capturé")
        for field, value in (("revision", "rev-2"), ("delimiter", ";"), ("engine", "csv-candidate-2"),
                             ("file_version", "fixture-v2"), ("file_sha256", sha(b"other"))):
            changed = dict(metadata, **{field: value})
            refused(lambda: load_artifact(directory, changed, source), "Incompatibilité refusée : " + field)
        artifact = directory / "artifact.json"
        envelope = json.loads(artifact.read_bytes())
        envelope["payload"]["records"][0]["values"][0] = "B"
        artifact.write_bytes(canonical(envelope))
        refused(lambda: load_artifact(directory, metadata, source), "Altération du contenu de l'artefact refusée")
        build_artifact(directory, metadata, data)
        require(load_artifact(directory, metadata, source) == payload, "Artefact reconstruit identique")
    print("Expérience synthétique locale ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, Rejected) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
