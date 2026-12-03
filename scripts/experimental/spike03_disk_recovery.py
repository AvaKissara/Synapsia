#!/usr/bin/env python3
"""Synthetic process interruptions around snapshot and artifact publication."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from spike03_artifact_identity import Rejected, canonical, sha
from spike03_snapshot_two_pass import ORIGINAL, first_pass, second_pass


IDENTITY = {"source_sha256": sha(ORIGINAL), "file_version": "source-1", "revision": "rev-1",
            "delimiter": ",", "engine": "experimental-1"}
STAGES = ("snapshot_pending", "snapshot_published", "artifact_pending", "artifact_published")
INTERRUPTED = 73


def load_snapshot(root, identity):
    try:
        data = (root / "snapshot.csv").read_bytes()
    except OSError as exc:
        raise Rejected("snapshot_missing") from exc
    if sha(data) != identity["source_sha256"]:
        raise Rejected("snapshot_identity")
    return data


def load_pair(root, identity):
    snapshot = load_snapshot(root, identity)
    try:
        artifact = json.loads((root / "artifact.json").read_bytes())
    except (OSError, ValueError) as exc:
        raise Rejected("artifact_missing_or_invalid") from exc
    if not isinstance(artifact, dict):
        raise Rejected("artifact_missing_or_invalid")
    return second_pass(snapshot, identity, artifact)


def publish_snapshot(root):
    data = (root / "source.csv").read_bytes()
    if sha(data) != IDENTITY["source_sha256"]:
        raise Rejected("source_identity")
    (root / "snapshot.pending").write_bytes(data)
    os.replace(root / "snapshot.pending", root / "snapshot.csv")


def publish_artifact(root):
    data = load_snapshot(root, IDENTITY)
    (root / "artifact.pending").write_bytes(canonical(first_pass(data, IDENTITY)))
    os.replace(root / "artifact.pending", root / "artifact.json")


def interrupted_worker(root, stage):
    data = (root / "source.csv").read_bytes()
    if sha(data) != IDENTITY["source_sha256"]:
        raise Rejected("source_identity")
    (root / "snapshot.pending").write_bytes(data)
    if stage == "snapshot_pending":
        os._exit(INTERRUPTED)
    os.replace(root / "snapshot.pending", root / "snapshot.csv")
    if stage == "snapshot_published":
        os._exit(INTERRUPTED)
    (root / "artifact.pending").write_bytes(canonical(first_pass(load_snapshot(root, IDENTITY), IDENTITY)))
    if stage == "artifact_pending":
        os._exit(INTERRUPTED)
    os.replace(root / "artifact.pending", root / "artifact.json")
    os._exit(INTERRUPTED)


def resume_worker(root):
    if not (root / "snapshot.csv").exists():
        publish_snapshot(root)
    if not (root / "artifact.json").exists():
        publish_artifact(root)
    return load_pair(root, IDENTITY)


def run_child(root, mode):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=(*STAGES, "resume"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mode == "resume":
        print(json.dumps(resume_worker(args.root)))
        return 0
    if args.mode:
        interrupted_worker(args.root, args.mode)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-disk-") as temporary:
        root = Path(temporary)
        for stage in STAGES:
            print(f"CAS — Interruption à {stage}", flush=True)
            case = root / stage
            case.mkdir()
            (case / "source.csv").write_bytes(ORIGINAL)
            child = run_child(case, stage)
            require(child.returncode == INTERRUPTED, "Interruption du processus confirmée à la frontière prévue")
            if stage != "artifact_published":
                reason = "snapshot_missing" if stage == "snapshot_pending" else "artifact_missing_or_invalid"
                refused(lambda: load_pair(case, IDENTITY), reason, "Une publication incomplète n'est pas réutilisée")
            else:
                require(load_pair(case, IDENTITY)["duplicate_references"] == [1, 3],
                        "L'artefact publié est déjà lisible")
            recovered = run_child(case, "resume")
            require(recovered.returncode == 0, "Un nouveau processus effectue la reprise")
            result = json.loads(recovered.stdout)
            require(result["duplicate_references"] == [1, 3] and result["rows"][2] == ["A", "invalid-date"],
                    "Les valeurs et les doublons attendus sont retrouvés")
            refused(lambda: load_pair(case, dict(IDENTITY, revision="rev-2")), "artifact_identity",
                    "Une révision incompatible est refusée")
            (case / "snapshot.csv").write_bytes(b"corrupt")
            refused(lambda: load_pair(case, IDENTITY), "snapshot_identity", "Une capture altérée est refusée")
    print("Interruptions de processus expérimentales ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, Rejected, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
