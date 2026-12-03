#!/usr/bin/env python3
"""Reproducible exploratory CSV and Polars grouping measurements, not D10-R."""

import argparse
import csv
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import polars as pl
except ImportError:
    print("NON CONCLUANT : Polars absent ; consulter docs/SPIKE_03_PREMIER_TEST.md.", file=sys.stderr)
    sys.exit(2)

from spike03_csv_candidate import FileRejected, read_csv


COLUMNS = ["key", "name", "text", "integer", "decimal", "date", "boolean", "c7", "c8", "c9", "c10", "c11"]
ROOT = Path(__file__).resolve().parents[2]


def values(number, scenario):
    key = number if scenario == "unique" else number % 1000
    return [f" K{key:06d} ", f"Nom{number:06d}", "texte-é", str(number), "12.30", "2026-01-01",
            "true", "a", "b", "c", "d", "e"]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def generate(path, rows, scenario):
    with path.open("x", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(COLUMNS)
        for number in range(rows):
            writer.writerow(values(number, scenario))


def worker(path, rows, scenario, expected_hash):
    if digest(path) != expected_hash:
        raise ValueError("empreinte avant lecture différente")
    start = time.perf_counter()
    parsed = read_csv(path, ",")
    read_end = time.perf_counter()
    if digest(path) != expected_hash:
        raise ValueError("empreinte après lecture différente")
    if parsed["headers"] != COLUMNS or len(parsed["records"]) != rows:
        raise ValueError("en-têtes ou nombre de lignes inattendus")
    # Check every logical record against the deterministic fixture definition.
    for number, record in enumerate(parsed["records"]):
        if record["logical_number"] != number + 1 or record["values"] != values(number, scenario):
            raise ValueError(f"ligne inattendue : {number + 1}")
    verify_end = time.perf_counter()
    frame = pl.DataFrame({"key": [r["values"][0] for r in parsed["records"]],
                          "logical_number": [r["logical_number"] for r in parsed["records"]]})
    frame = frame.with_columns(pl.col("key").str.strip_chars())
    transform_end = time.perf_counter()
    groups = frame.group_by("key").len().filter(pl.col("len") > 1)
    count = groups.height
    duplicate_rows = int(groups["len"].sum() or 0)
    group_end = time.perf_counter()
    expected_groups = 0 if scenario == "unique" else min(1000, max(0, rows - 1000))
    expected_rows = 0 if scenario == "unique" else (2 * (rows - 1000) if rows < 2000 else rows)
    if (count, duplicate_rows) != (expected_groups, expected_rows):
        raise ValueError(f"doublons inattendus : {count}, {duplicate_rows}")
    actual_groups = dict(groups.iter_rows())
    expected_members = {} if scenario == "unique" else {
        f"K{key:06d}": rows // 1000 + (1 if key < rows % 1000 else 0)
        for key in range(1000) if rows // 1000 + (1 if key < rows % 1000 else 0) > 1}
    if actual_groups != expected_members:
        raise ValueError("composition des groupes de doublons inattendue")
    rss = None
    if sys.platform.startswith("linux"):
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    return {"read_seconds": read_end - start, "verification_seconds": verify_end - read_end,
            "frame_and_trim_seconds": transform_end - verify_end, "group_seconds": group_end - transform_end,
            "duplicate_groups": count, "duplicate_rows": duplicate_rows, "process_peak_rss_bytes": rss}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, choices=[2000, 100000], default=100000)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--scenario", choices=["unique", "duplicates"], help=argparse.SUPPRESS)
    parser.add_argument("--sha256", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.file, args.rows, args.scenario, args.sha256)))
        return 0
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    state = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    report = {"format": 1, "created_utc": datetime.now(timezone.utc).isoformat(), "commit": commit,
              "git_clean": not bool(state), "git_status": state, "platform": platform.platform(),
              "python": platform.python_version(), "polars": pl.__version__, "rows": args.rows,
              "logical_cpus_available": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
              "repetitions": 3, "scenarios": {}}
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-measure-") as temporary:
        for scenario in ("unique", "duplicates"):
            path = Path(temporary) / (scenario + ".csv")
            generate(path, args.rows, scenario)
            fingerprint = digest(path)
            print(f"Scénario {scenario} : {args.rows} lignes, {path.stat().st_size} octets, SHA-256 {fingerprint}", flush=True)
            results = []
            for index in range(4):
                command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--file", str(path),
                           "--rows", str(args.rows), "--scenario", scenario, "--sha256", fingerprint]
                proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
                if proc.returncode:
                    raise RuntimeError(f"{scenario} parcours {index}: {proc.stderr.strip()}")
                result = json.loads(proc.stdout)
                print(f"  {'échauffement' if index == 0 else 'mesure ' + str(index)} : lecture={result['read_seconds']:.3f}s "
                      f"préparation={result['frame_and_trim_seconds']:.3f}s groupement={result['group_seconds']:.3f}s "
                      f"pic_RSS={result['process_peak_rss_bytes']} octets", flush=True)
                results.append(result)
            metrics = ("read_seconds", "verification_seconds", "frame_and_trim_seconds", "group_seconds", "process_peak_rss_bytes")
            summary = {}
            for metric in metrics:
                samples = [result[metric] for result in results[1:] if result[metric] is not None]
                if samples:
                    summary[metric] = {"min": min(samples), "median": statistics.median(samples), "max": max(samples)}
            report["scenarios"][scenario] = {"file_sha256": fingerprint, "file_bytes": path.stat().st_size,
                                              "warmup": results[0], "runs": results[1:], "summary": summary}
    output = ROOT / ".local" / "spike03" / "measurements"
    output.mkdir(parents=True, exist_ok=True)
    destination = output / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ_") + uuid.uuid4().hex[:8] + ".json")
    with destination.open("x", encoding="utf-8") as target:
        json.dump(report, target, ensure_ascii=False, indent=2)
        target.write("\n")
    print(f"Résultats : {destination}")
    print("Mesures exploratoires d'un processus ; ni D10-R ni qualification ER-01.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, FileRejected, subprocess.SubprocessError, pl.exceptions.PolarsError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
