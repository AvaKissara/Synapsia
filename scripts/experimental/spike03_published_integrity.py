#!/usr/bin/env python3
"""Synthetic integrity and cleanup checks for experimental hard-link publication."""

import json
import queue
import subprocess
import sys
import tempfile
from pathlib import Path

from spike03_artifact_identity import Rejected, canonical, sha
from spike03_concurrent_publish import Child, artifact
from spike03_snapshot_two_pass import ORIGINAL, second_pass


IDENTITY = {"source_sha256": sha(ORIGINAL), "file_version": "source-1", "revision": "rev-1",
            "delimiter": ",", "engine": "experimental-1"}


def capture_verified(path, expected_hash):
    data = path.read_bytes()
    if sha(data) != expected_hash:
        raise Rejected("artifact_digest")
    return data


def consume(data):
    return second_pass(ORIGINAL, IDENTITY, json.loads(data))


def cleanup_pending(root, actor, process):
    # Only a child tracked directly by this test can establish its own completion.
    if process.poll() is None:
        return "active"
    (root / (actor + ".pending")).unlink()
    return "removed"


def require(condition, label):
    if not condition:
        raise AssertionError(label)
    print("OK", label, flush=True)


def main():
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-integrity-") as temporary:
        root = Path(temporary)
        print("CAS 1 — Modification après publication", flush=True)
        case = root / "integrity"
        case.mkdir()
        child = Child(case, "A", "rev-1")
        try:
            require(child.receive() == "READY", "Le producteur prépare son fichier")
            child.go()
            require(child.receive() == "PUBLISHED" and child.proc.wait(timeout=10) == 0,
                    "La publication et la fin du producteur sont confirmées")
            final = case / "artifact.json"
            pending = case / "A.pending"
            expected_hash = sha(artifact("rev-1"))
            captured = capture_verified(final, expected_hash)
            require(consume(captured)["duplicate_references"] == [1, 3], "Le contenu initial est vérifié")
            changed = json.loads(pending.read_bytes())
            changed["result"]["duplicate_groups"]["A"] = [1]
            changed["result_sha256"] = sha(canonical(changed["result"]))
            pending.write_bytes(canonical(changed))
            require(final.read_bytes() == pending.read_bytes() and final.read_bytes() != captured,
                    "Une modification par le nom temporaire modifie aussi le nom publié")
            try:
                capture_verified(final, expected_hash)
            except Rejected as exc:
                require(str(exc) == "artifact_digest", "L'empreinte attendue détecte la modification")
            else:
                raise AssertionError("altération non détectée")
            require(consume(captured)["duplicate_references"] == [1, 3],
                    "La copie en mémoire déjà vérifiée conserve les données initiales")
        finally:
            child.stop()

        print("CAS 2 — Nettoyage après fin confirmée", flush=True)
        case = root / "cleanup"
        case.mkdir()
        children = []
        try:
            children.append(Child(case, "A", "rev-1"))
            children.append(Child(case, "B", "rev-2"))
            require([child.receive() for child in children] == ["READY", "READY"], "Deux fichiers temporaires sont préparés")
            require(cleanup_pending(case, "A", children[0].proc) == "active" and (case / "A.pending").exists(),
                    "Le fichier du producteur actif est conservé")
            children[1].proc.kill()
            children[1].proc.wait(timeout=10)
            require(children[1].proc.returncode != 0, "La fin du second producteur est confirmée")
            require(cleanup_pending(case, "B", children[1].proc) == "removed" and not (case / "B.pending").exists(),
                    "Le fichier abandonné identifié est supprimé après cette fin")
            children[0].go()
            require(children[0].receive() == "PUBLISHED" and children[0].proc.wait(timeout=10) == 0,
                    "Le producteur actif peut encore publier et terminer")
            require(cleanup_pending(case, "A", children[0].proc) == "removed", "Le nom temporaire du gagnant est supprimé")
            data = capture_verified(case / "artifact.json", sha(artifact("rev-1")))
            require(consume(data)["duplicate_references"] == [1, 3], "L'artefact publié reste lisible et conforme")
        finally:
            for child in children:
                child.stop()
    print("Contrôles expérimentaux ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, Rejected, queue.Empty, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
