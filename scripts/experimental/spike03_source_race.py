#!/usr/bin/env python3
"""Controlled source modifications across artifact preparation and reuse."""

import os
import queue
import sys
import tempfile
import threading
from pathlib import Path

from spike03_artifact_identity import Rejected, build_artifact, capture, load_artifact, sha


ORIGINAL = b"key,date\nA,2026-01-01\n"
MODIFIED = b"key,date\nB,2026-01-01\n"


def require(condition, label):
    if not condition:
        raise AssertionError(label)
    print("OK", label, flush=True)


def scenario(root, phase):
    directory = root / phase
    directory.mkdir()
    source = directory / "source.csv"
    source.write_bytes(ORIGINAL)
    metadata = {"file_version": "source-1", "file_sha256": sha(ORIGINAL), "revision": "rev-1",
                "delimiter": ",", "encoding": "utf-8-sig", "engine": "csv-candidate-1"}
    events = queue.Queue()
    resume = threading.Event()
    outcome = {}

    def worker():
        try:
            data = capture(source, metadata["file_sha256"])
            build_artifact(directory, metadata, data, interrupt=True)
            if phase == "before_publish":
                events.put("prepared")
                if not resume.wait(10):
                    raise TimeoutError("barrière de publication")
                capture(source, metadata["file_sha256"])
                os.replace(directory / "artifact.pending", directory / "artifact.json")
                outcome["status"] = "published"
            else:
                capture(source, metadata["file_sha256"])
                os.replace(directory / "artifact.pending", directory / "artifact.json")
                events.put("published")
                if not resume.wait(10):
                    raise TimeoutError("barrière de réutilisation")
                outcome["payload"] = load_artifact(directory, metadata, source)
                outcome["status"] = "reused"
        except Rejected as exc:
            outcome["status"] = "rejected"
            outcome["reason"] = str(exc)
        except Exception as exc:
            outcome["status"] = "error"
            outcome["reason"] = repr(exc)
        finally:
            events.put("done")

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    try:
        event = events.get(timeout=15)
        require(event == ("prepared" if phase == "before_publish" else "published"),
                "La préparation atteint la barrière attendue")
        artifact = directory / "artifact.json"
        if phase == "before_publish":
            require((directory / "artifact.pending").exists() and not artifact.exists(),
                    "L'artefact préparé n'est pas publié")
        else:
            require(artifact.exists(), "L'artefact initial est publié avant la modification")
        source.write_bytes(MODIFIED)
        require(len(ORIGINAL) == len(MODIFIED) and sha(source.read_bytes()) != metadata["file_sha256"],
                "La source est modifiée à taille identique pendant la pause")
    finally:
        resume.set()
        thread.join(timeout=15)
    require(not thread.is_alive(), "Le traitement suspendu s'est terminé")
    require(outcome.get("status") == "rejected" and outcome.get("reason") == "source_changed",
            "La source différente est refusée par le contrôle suivant")
    require("payload" not in outcome, "Aucun résultat n'est remis au consommateur")
    if phase == "before_publish":
        require(not (directory / "artifact.json").exists(), "Aucun artefact complet n'est publié")
    else:
        require((directory / "artifact.json").exists(), "L'artefact précédent reste présent mais non réutilisé")
        source.write_bytes(ORIGINAL)
        payload = load_artifact(directory, metadata, source)
        require(payload["records"] == [{"logical_number": 1, "values": ["A", "2026-01-01"]}],
                "Après restauration de la source initiale, l'artefact correspond à la capture")


def main():
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-race-") as temporary:
        root = Path(temporary)
        print("CAS 1 — Modification après préparation, avant publication", flush=True)
        scenario(root, "before_publish")
        print("CAS 2 — Modification après publication, avant réutilisation", flush=True)
        scenario(root, "before_reuse")
    print("Barrières expérimentales ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, queue.Empty) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
