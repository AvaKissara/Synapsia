#!/usr/bin/env python3
"""Run selected SPIKE-02 experiments and retain local evidence."""

import datetime
import os
import platform
import sys
from pathlib import Path

from spike01_campaign import ROOT, capture


def container_case(service, script=None):
    args = ["docker", "compose", "--profile", "tools", "run", "--rm", "--no-deps", service]
    if script:
        args.append("/workspace/" + script)
    return args


CASES = [
    ("01-admission", container_case("spike02-admission")),
    ("02-global-slot", container_case("spike02-admission", "spike02_global_admission.py")),
    ("03-transactional-outbox", container_case("spike02-admission", "spike02_transactional_outbox.py")),
    ("04-admission-commit-loss", container_case("spike02-admission", "spike02_admission_commit_loss.py")),
    ("05-publish", container_case("spike02-messaging")),
    ("06-confirm-loss", container_case("spike02-messaging", "spike02_confirm_loss.py")),
    ("07-ack-recovery", container_case("spike02-messaging", "spike02_ack_recovery.py")),
    ("08-unacked-redelivery", container_case("spike02-messaging", "spike02_unacked_redelivery.py")),
    ("09-redelivery-recovery", container_case("spike02-messaging", "spike02_redelivery_recovery.py")),
    ("10-wrong-route", container_case("spike02-messaging", "spike02_wrong_route.py")),
    ("11-integrated-recovery", container_case("spike02-messaging", "spike02_integrated_recovery.py")),
    ("12-revoked-redelivery", container_case("spike02-messaging", "spike02_revoked_redelivery.py")),
    ("13-relay-claim", container_case("spike02-messaging", "spike02_relay_claim.py")),
    ("14-live-worker", container_case("spike02-coordination")),
]


def main():
    if os.name != "posix":
        raise RuntimeError("Lancer la campagne depuis Ubuntu sur le portable")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = ROOT / ".local" / "qualification" / "spike02" / (stamp + "_" + os.urandom(3).hex())
    directory.mkdir(parents=True, mode=0o700)
    print(f"Dossier des preuves locales : {directory}", flush=True)
    metadata = [f"Début UTC : {datetime.datetime.now(datetime.timezone.utc).isoformat()}",
                f"Plateforme : {platform.platform()}", f"Python hôte : {platform.python_version()}"]
    git_clean = False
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
    for image_name in ("postgres:18.4", "rabbitmq:4.4.1", "python:3.14.2-slim",
                       "synapsia-experimental-spike02-admission", "synapsia-experimental-spike02-messaging",
                       "synapsia-experimental-spike02-coordination"):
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
        (directory / f"{label}.log").write_text(
            f"Début UTC : {started}\nFin UTC : {ended}\nCode : {code}\n\n{output}", encoding="utf-8")
        status = "réussi" if code == 0 else "non concluant"
        results.append((label, status))
        print(f"{label} : {status}", flush=True)
        if code != 0:
            print("Campagne interrompue ; consulter le journal du scénario avant de reprendre.", flush=True)
            break

    complete = len(results) == len(CASES) and all(status == "réussi" for _, status in results)
    lines = ["# Campagne SPIKE-02 — résultats bruts", "", f"Dossier : {directory}",
             f"Git propre au départ : {'oui' if git_clean else 'non ou non vérifié'}", "",
             "| Scénario | Résultat du script |", "| --- | --- |"]
    lines.extend(f"| {label} | {status} |" for label, status in results)
    lines += ["", f"Tous les scénarios sélectionnés ont terminé avec le code zéro : {'oui' if complete else 'non'}.",
              "", "Cette campagne ne qualifie pas automatiquement SPIKE-02. Elle ne redémarre pas RabbitMQ, "
              "ne teste pas les scénarios absents ni un service d'API et de récupération de production. "
              "Les identifiants sont aléatoires. Examiner les journaux, l'état Git, les digests et les critères "
              "avant toute conclusion.", ""]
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
