#!/usr/bin/env python3
"""Measure an eager CSV candidate on a wide, near-limit synthetic file."""

import argparse
import json
import os
import platform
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

from spike03_csv_candidate import FileRejected, MAX_BYTES, read_csv
from spike03_measure import digest


ROOT = Path(__file__).resolve().parents[2]
HEADERS = ["key"] + [f"value_{i:02d}" for i in range(1, 50)]


def generate(path, rows):
    with path.open("xb") as target:
        target.write((",".join(HEADERS) + "\n").encode("utf-8"))
        for number in range(rows):
            value = f"v{number:06d}é"
            target.write((f"K{number:06d}," + ",".join([value] * 49) + "\n").encode("utf-8"))


def worker(path, rows, expected_hash):
    if path.stat().st_size > MAX_BYTES or digest(path) != expected_hash:
        raise ValueError("taille ou empreinte d'entrée incorrecte")
    start = time.perf_counter()
    parsed = read_csv(path, ",")
    read_end = time.perf_counter()
    if digest(path) != expected_hash or parsed["headers"] != HEADERS or len(parsed["records"]) != rows:
        raise ValueError("identité, en-têtes ou nombre de lignes inattendus")
    for number, record in enumerate(parsed["records"]):
        expected = f"v{number:06d}é"
        row = record["values"]
        if (record["logical_number"] != number + 1 or len(row) != 50 or row[0] != f"K{number:06d}"
                or any(value != expected for value in row[1:])):
            raise ValueError(f"valeurs ou référence invalides : ligne {number + 1}")
    checked = time.perf_counter()
    keys = pl.Series("key", [row["values"][0] for row in parsed["records"]])
    if keys.n_unique() != rows:
        raise ValueError("clés inattendues")
    grouped = time.perf_counter()
    peak = None
    if sys.platform.startswith("linux"):
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    return {"read_seconds": read_end - start, "verification_seconds": checked - read_end,
            "key_check_seconds": grouped - checked, "process_peak_rss_bytes": peak,
            "rows_verified": rows, "columns_verified": 50, "distinct_keys": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, choices=[100, 100000], default=100000)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--sha256", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.file, args.rows, args.sha256)))
        return 0
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    state = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    report = {"format": 1, "created_utc": datetime.now(timezone.utc).isoformat(), "commit": commit,
              "git_clean": not bool(state), "git_status": state, "platform": platform.platform(),
              "python": platform.python_version(), "polars": pl.__version__, "rows": args.rows,
              "logical_cpus_available": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
              "status": "non_concluant"}
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-pressure-") as temporary:
        path = Path(temporary) / "pressure.csv"
        generate(path, args.rows)
        fingerprint = digest(path)
        report.update({"file_bytes": path.stat().st_size, "file_sha256": fingerprint})
        print(f"Fichier : {args.rows} lignes, 50 colonnes, {path.stat().st_size} octets, SHA-256 {fingerprint}", flush=True)
        command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--file", str(path),
                   "--rows", str(args.rows), "--sha256", fingerprint]
        proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        report["worker_returncode"] = proc.returncode
        if proc.returncode == 0:
            report["result"] = json.loads(proc.stdout)
            report["status"] = "termine"
            result = report["result"]
            print(f"OK {result['rows_verified']} lignes et 50 colonnes vérifiées ; clés uniques", flush=True)
            print(f"Lecture={result['read_seconds']:.3f}s vérification={result['verification_seconds']:.3f}s "
                  f"clés={result['key_check_seconds']:.3f}s pic_RSS={result['process_peak_rss_bytes']} octets", flush=True)
        else:
            report["worker_error"] = proc.stderr[-4000:]
            print(f"ÉCHEC / NON CONCLUANT : processus terminé avec code {proc.returncode} ; {proc.stderr.strip()}", file=sys.stderr)
    output = ROOT / ".local" / "spike03" / "measurements"
    output.mkdir(parents=True, exist_ok=True)
    destination = output / (datetime.now(timezone.utc).strftime("pressure_%Y%m%dT%H%M%SZ_") + uuid.uuid4().hex[:8] + ".json")
    with destination.open("x", encoding="utf-8") as target:
        json.dump(report, target, ensure_ascii=False, indent=2)
        target.write("\n")
    print(f"Résultats : {destination}")
    print("Une mesure exploratoire par processus ; SPIKE-03 reste non qualifié.")
    return int(report["status"] != "termine")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, FileRejected, subprocess.SubprocessError, pl.exceptions.PolarsError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
