#!/usr/bin/env python3
"""Run selected SPIKE-01 experiments and retain evidence under .local/."""

import datetime
import os
import platform
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CASES = [
    ("01-lock", [sys.executable, "scripts/experimental/spike01_lock.py"]),
    ("02-session-loss", [sys.executable, "scripts/experimental/spike01_session_loss.py"]),
    ("03-lock-transactions", [sys.executable, "scripts/experimental/spike01_lock_transactions.py"]),
    ("04-writer-privileges", [sys.executable, "scripts/experimental/spike01_writer_privileges.py"]),
    ("05-sqlalchemy", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-python"]),
    ("06-sqlalchemy-reconnect", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-python", "/workspace/spike01_sqlalchemy_reconnect.py"]),
    ("07-network-recovery", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-recovery"]),
    ("08-internal-commit-loss", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-recovery", "/workspace/spike01_internal_commit_loss.py"]),
    ("09-coordinated-workers", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-coordination"]),
    ("10-worker-decisions", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-coordination", "/workspace/spike01_worker_decisions.py"]),
    ("11-batch-finalization", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-recovery", "/workspace/spike01_batch_finalization.py"]),
    ("12-reject-threshold", ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", "spike01-recovery", "/workspace/spike01_reject_threshold.py"]),
]


def capture(args, timeout=30):
    try:
        result = subprocess.run(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", timeout=timeout, check=False)
        return result.returncode, result.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"Commande indisponible ou délai dépassé : {type(exc).__name__}\n"


def main():
    if os.name != "posix":
        raise RuntimeError("Lancer la campagne depuis Ubuntu sur le portable")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = ROOT / ".local" / "qualification" / "spike01" / (stamp + "_" + os.urandom(3).hex())
    directory.mkdir(parents=True, mode=0o700)
    print(f"Dossier des preuves locales : {directory}", flush=True)
    metadata = [f"Début UTC : {datetime.datetime.now(datetime.timezone.utc).isoformat()}",
                f"Plateforme : {platform.platform()}", f"Python hôte : {platform.python_version()}"]
    for label, args in [
        ("Commit", ["git", "rev-parse", "HEAD"]),
        ("État Git", ["git", "status", "--porcelain", "--untracked-files=normal"]),
        ("Docker", ["docker", "version", "--format", "{{.Server.Version}}"]),
        ("Docker Compose", ["docker", "compose", "version"]),
        ("Services", ["docker", "compose", "ps"]),
        ("Images déclarées", ["docker", "compose", "--profile", "tools", "config", "--images"]),
    ]:
        code, output = capture(args)
        metadata.append(f"\n{label} (code {code}) :\n{output.rstrip()}")
        if label == "État Git":
            git_clean = code == 0 and not output.strip()
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        memory = next((line for line in meminfo.read_text(encoding="utf-8").splitlines()
                       if line.startswith("MemTotal:")), "inconnu")
        metadata.append(f"\nMémoire WSL : {memory}")
    metadata.append(f"\nCPU logiques disponibles : {os.cpu_count()}")
    # Inspect known image names; build tags vary across Compose configurations,
    # so unavailable names are retained as gaps rather than guessed.
    for image_name in ("postgres:18.4", "python:3.14.2-slim",
                       "synapsia-experimental-spike01-python", "synapsia-experimental-spike01-recovery",
                       "synapsia-experimental-spike01-coordination"):
        code, output = capture(["docker", "image", "inspect", "--format",
                                "{{.Id}} {{json .RepoDigests}}", image_name])
        metadata.append(f"\nImage {image_name} (code {code}) : {output.strip()}")
    (directory / "environnement.txt").write_text("\n".join(metadata) + "\n", encoding="utf-8")

    results = []
    for label, args in CASES:
        print(f"\nExécution : {label}", flush=True)
        started = datetime.datetime.now(datetime.timezone.utc).isoformat()
        code, output = capture(args, timeout=300)
        ended = datetime.datetime.now(datetime.timezone.utc).isoformat()
        # Only the predefined test commands are recorded. Review files before
        # sharing: local paths and synthetic identifiers can still appear.
        (directory / f"{label}.log").write_text(
            f"Début UTC : {started}\nFin UTC : {ended}\nCode : {code}\n\n{output}", encoding="utf-8")
        status = "réussi" if code == 0 else "non concluant"
        results.append((label, status))
        print(f"{label} : {status}", flush=True)
        if code != 0:
            print("Campagne interrompue ; consulter le journal du scénario avant de reprendre.", flush=True)
            break

    complete = len(results) == len(CASES) and all(status == "réussi" for _, status in results)
    lines = ["# Campagne SPIKE-01 — résultats bruts", "", f"Dossier : {directory}",
             f"Git propre au départ : {'oui' if git_clean else 'non ou non vérifié'}", "",
             "| Scénario | Résultat du script |", "| --- | --- |"]
    lines.extend(f"| {label} | {status} |" for label, status in results)
    lines += ["", f"Tous les scénarios sélectionnés ont terminé avec le code zéro : {'oui' if complete else 'non'}.",
              "", "Cette campagne ne qualifie pas automatiquement SPIKE-01. Elle n'exécute pas le scénario "
              "d'arrêt réel du service cible, les contrôles de tous les scripts isolés, ni les scénarios manquants "
              "du protocole. Les fixtures utilisent des identifiants aléatoires. Examiner les journaux, "
              "l'état Git, les digests et les critères avant toute conclusion.", ""]
    (directory / "bilan.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nBilan : {directory / 'bilan.md'}", flush=True)
    if not complete or not git_clean:
        print("Résultat global non concluant : scénario incomplet ou état Git non propre.", flush=True)
        return 1
    print("Scénarios sélectionnés terminés ; revue des preuves encore nécessaire.", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
