#!/usr/bin/env python3
"""Experimental no-replace artifact publication by synchronized processes."""

import argparse
import os
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from spike03_artifact_identity import canonical, sha
from spike03_snapshot_two_pass import ORIGINAL, first_pass


def artifact(revision):
    identity = {"source_sha256": sha(ORIGINAL), "file_version": "source-1", "revision": revision,
                "delimiter": ",", "engine": "experimental-1"}
    return canonical(first_pass(ORIGINAL, identity))


def publish(root, actor, revision):
    staging = root / (actor + ".pending")
    with staging.open("xb") as output:
        output.write(artifact(revision))
    print("READY", flush=True)
    if sys.stdin.readline().strip() != "GO":
        raise ValueError("barrière interrompue")
    destination = root / "artifact.json"
    try:
        # Both files are in the same directory; creation fails if the name exists.
        os.link(staging, destination)
    except FileExistsError:
        print("IDENTICAL" if destination.read_bytes() == artifact(revision) else "CONFLICT", flush=True)
    else:
        print("PUBLISHED", flush=True)


class Child:
    def __init__(self, root, actor, revision):
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--root", str(root),
                                      "--actor", actor, "--revision", revision],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.strip())
        self.lines.put("EOF")

    def receive(self):
        return self.lines.get(timeout=20)

    def go(self):
        self.proc.stdin.write("GO\n")
        self.proc.stdin.flush()

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        self.reader.join(timeout=10)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.stderr.close()


def require(condition, label):
    if not condition:
        raise AssertionError(label)
    print("OK", label, flush=True)


def concurrent_case(root, revisions, interrupted=False):
    root.mkdir()
    children = []
    try:
        children.append(Child(root, "A", revisions[0]))
        children.append(Child(root, "B", revisions[1]))
        require([child.receive() for child in children] == ["READY", "READY"],
                "Deux producteurs ont préparé leurs fichiers distincts")
        require(not (root / "artifact.json").exists(), "Aucun résultat n'est visible avant publication")
        if interrupted:
            children[0].proc.kill()
            children[0].proc.wait(timeout=10)
            require(children[0].proc.returncode != 0, "Le premier producteur est interrompu avant publication")
            children[1].go()
            require(children[1].receive() == "PUBLISHED", "Le second producteur publie après interruption")
            require(children[1].proc.wait(timeout=10) == 0, "Le second producteur termine sans erreur")
            require((root / "artifact.json").read_bytes() == artifact(revisions[1]),
                    "L'artefact publié correspond au second producteur")
            require((root / "A.pending").exists(), "Le fichier temporaire abandonné reste distinct")
        else:
            for child in children:
                child.go()
            outcomes = [child.receive() for child in children]
            require(outcomes.count("PUBLISHED") == 1, "Un seul producteur publie le nom final")
            expected = "IDENTICAL" if revisions[0] == revisions[1] else "CONFLICT"
            require(outcomes.count(expected) == 1,
                    "Le second reconnaît un résultat identique" if expected == "IDENTICAL"
                    else "La révision différente est signalée comme conflit")
            for child in children:
                require(child.proc.wait(timeout=10) == 0, "Le producteur termine sans erreur")
            winner = outcomes.index("PUBLISHED")
            require((root / "artifact.json").read_bytes() == artifact(revisions[winner]),
                    "Le contenu publié correspond au gagnant et reste inchangé")
    finally:
        for child in children:
            child.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--actor", choices=["A", "B"], help=argparse.SUPPRESS)
    parser.add_argument("--revision", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.actor:
        publish(args.root, args.actor, args.revision)
        return 0
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-publish-") as temporary:
        root = Path(temporary)
        print("CAS 1 — Deux producteurs, même révision", flush=True)
        concurrent_case(root / "identical", ("rev-1", "rev-1"))
        print("CAS 2 — Deux producteurs, révisions différentes", flush=True)
        concurrent_case(root / "different", ("rev-1", "rev-2"))
        print("CAS 3 — Producteur interrompu avant publication", flush=True)
        concurrent_case(root / "interrupted", ("rev-1", "rev-2"), interrupted=True)
    print("Publication expérimentale ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, queue.Empty, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
