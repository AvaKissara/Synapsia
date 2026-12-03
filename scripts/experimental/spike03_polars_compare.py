#!/usr/bin/env python3
"""Compare raw Polars CSV observations with the SPIKE-03 fixture oracle."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

try:
    import polars as pl
except ImportError:
    print("NON CONCLUANT : Polars absent ; consulter docs/SPIKE_03_PREMIER_TEST.md.", file=sys.stderr)
    sys.exit(2)

from spike03_compare import DEFAULT_FIXTURES, check, run_case


def observe(path, case):
    try:
        frame = pl.read_csv(path, separator=case["delimiter"], infer_schema=False,
                            missing_utf8_is_empty_string=True, raise_if_empty=True,
                            truncate_ragged_lines=False, encoding="utf8")
    except (pl.exceptions.PolarsError, UnicodeDecodeError) as exc:
        return {"status": "reject_file", "error": type(exc).__name__}
    return {"status": "accept", "headers": frame.columns,
            "records": [{"logical_number": index, "values": list(row)}
                        for index, row in enumerate(frame.iter_rows(), 1)]}


def differences(case, result):
    expected = case["expected"]
    issues = []
    if result["status"] != expected["status"]:
        return [f"statut attendu={expected['status']} observé={result['status']}"]
    if result["status"] == "reject_file":
        # A raw parser exception does not establish an equivalent reason.
        return []
    for key in ("headers", "records"):
        if key in expected and result[key] != expected[key]:
            issues.append(key + " différent")
    if "logical_record_count" in expected and len(result["records"]) != expected["logical_record_count"]:
        issues.append("nombre logique différent")
    if "logical_value_utf8_bytes" in expected:
        value = result["headers"][0] if expected["location"] == "header" else result["records"][0]["values"][0]
        raw = value.encode("utf-8")
        if len(raw) != expected["logical_value_utf8_bytes"] or hashlib.sha256(raw).hexdigest() != expected["logical_value_sha256"]:
            issues.append("valeur longue différente")
    if case["id"] == "global_duplicates":
        # Independent Polars group operation; do not filter rows with invalid dates.
        frame = pl.DataFrame({"key": [r["values"][0] for r in result["records"]],
                              "number": [r["logical_number"] for r in result["records"]]})
        grouped = (frame.with_columns(pl.col("key").str.strip_chars())
                   .group_by("key").agg(pl.col("number")).filter(pl.col("number").list.len() > 1))
        groups = sorted([{"transformed_key": row[0], "logical_numbers": sorted(row[1])}
                         for row in grouped.iter_rows()], key=lambda row: row["transformed_key"])
        if groups != expected["duplicate_groups"]:
            issues.append("doublons différents")
        for item in expected["unicode_distinct"]:
            if result["records"][item["logical_number"] - 1]["values"][0] != item["key"]:
                issues.append("clé Unicode différente")
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    args = parser.parse_args()
    manifest = json.loads((args.fixtures / "manifest.json").read_text(encoding="utf-8"))
    check(manifest["version"], 1, "version du manifeste")
    print(f"Polars {pl.__version__} ; lecture brute, sans adaptateur de validation")
    count = 0
    for case in manifest["cases"]:
        run_case(args.fixtures, case)  # Verify fixture hash and the Python reference first.
        result = observe(args.fixtures / case["file"], case)
        issues = differences(case, result)
        if issues:
            count += 1
            print(f"DIVERGENCE {case['id']} : {', '.join(issues)}")
        elif result["status"] == "reject_file":
            print(f"REJET {case['id']} : {result['error']} ; motif non comparé")
        else:
            print(f"CONFORME {case['id']}")
    print(f"{count} divergence(s) de lecture ou de valeur sur {len(manifest['cases'])} cas")
    print("Rejets : seul le statut est comparé. Dates, comptage des rejets, mémoire et performance restent à qualifier.")
    print("Résultats descriptifs ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, AssertionError, IndexError, TypeError, pl.exceptions.PolarsError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
