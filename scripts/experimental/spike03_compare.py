#!/usr/bin/env python3
"""Compare a CSV candidate with the separately prepared fixture manifest."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from spike03_csv_candidate import FileRejected, analyze_fixture_keys, read_csv


DEFAULT_FIXTURES = Path(__file__).resolve().parents[2] / ".local" / "spike03" / "fixtures"


def check(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: attendu {expected!r}, obtenu {actual!r}")


def run_case(root, case):
    name = case["file"]
    if Path(name).name != name or case["encoding"] != "utf-8-sig" or case["header"] is not True:
        raise ValueError("unsupported fixture parameters")
    path = root / name
    check(hashlib.sha256(path.read_bytes()).hexdigest(), case["file_sha256"], "empreinte du fichier")
    expected = case["expected"]
    try:
        result = read_csv(path, case["delimiter"])
    except FileRejected as exc:
        check(expected["status"], "reject_file", "statut")
        check(exc.reason, expected["reason"], "motif expérimental")
        return
    check(expected["status"], "accept", "statut")
    if "headers" in expected:
        check(result["headers"], expected["headers"], "en-têtes")
    if "records" in expected:
        check(result["records"], expected["records"], "enregistrements logiques")
    if "logical_record_count" in expected:
        check(len(result["records"]), expected["logical_record_count"], "nombre logique")
    if "logical_value_utf8_bytes" in expected:
        value = result["headers"][0] if expected["location"] == "header" else result["records"][0]["values"][0]
        raw = value.encode("utf-8")
        check(len(raw), expected["logical_value_utf8_bytes"], "longueur UTF-8 logique")
        check(hashlib.sha256(raw).hexdigest(), expected["logical_value_sha256"], "empreinte de la valeur")
    if case["id"] == "global_duplicates":
        analysis = analyze_fixture_keys(result["records"])
        for key in ("duplicate_groups", "invalid_date_logical_numbers", "unique_rejected_logical_numbers"):
            check(analysis[key], expected[key], key)
        for item in expected["unicode_distinct"]:
            check(result["records"][item["logical_number"] - 1]["values"][0], item["key"], "clé Unicode")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    args = parser.parse_args()
    manifest = json.loads((args.fixtures / "manifest.json").read_text(encoding="utf-8"))
    check(manifest["version"], 1, "version du manifeste")
    failures = 0
    for case in manifest["cases"]:
        try:
            run_case(args.fixtures, case)
            print("OK", case["id"], flush=True)
        except (AssertionError, KeyError, OSError, ValueError) as exc:
            failures += 1
            print(f"ÉCHEC {case.get('id', 'inconnu')}: {exc}", file=sys.stderr, flush=True)
    print(f"{len(manifest['cases']) - failures}/{len(manifest['cases'])} cas conformes aux attentes expérimentales")
    print("Cette comparaison ne qualifie pas SPIKE-03 dans son ensemble.")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, AssertionError, json.JSONDecodeError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
