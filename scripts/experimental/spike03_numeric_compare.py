#!/usr/bin/env python3
"""Compare numeric and composite-key candidate results with explicit expectations."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from spike03_csv_candidate import FileRejected, read_csv
from spike03_numeric_candidate import ValueRejected, analyze_composite, parse_decimal, parse_integer


DEFAULT_FIXTURES = Path(__file__).resolve().parents[2] / ".local" / "spike03" / "numeric"


def check(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: attendu {expected!r}, obtenu {actual!r}")


def evaluate(cases, convert, label):
    failures = 0
    for index, case in enumerate(cases, 1):
        try:
            try:
                result = convert(case)
            except ValueRejected as exc:
                check(exc.reason, case.get("expected_error"), "motif")
            else:
                check(result, case.get("expected"), "valeur")
            print(f"OK {label}_{index:02d}", flush=True)
        except (AssertionError, KeyError, ValueError) as exc:
            failures += 1
            print(f"ÉCHEC {label}_{index:02d}: {exc}", file=sys.stderr, flush=True)
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    args = parser.parse_args()
    manifest = json.loads((args.fixtures / "manifest.json").read_text(encoding="utf-8"))
    check(manifest["version"], 1, "version du manifeste")
    check(manifest["integer_type"], "signed_64_bit", "type entier")
    decimal_type = manifest["decimal_type"]
    failures = evaluate(manifest["integer_cases"], lambda case: str(parse_integer(case["input"])), "integer")
    failures += evaluate(manifest["decimal_cases"],
                         lambda case: format(parse_decimal(case["input"], case["separator"],
                                                           decimal_type["precision"], decimal_type["scale"]), "f"),
                         "decimal")
    try:
        case = manifest["composite"]
        if Path(case["file"]).name != case["file"]:
            raise ValueError("invalid fixture path")
        path = args.fixtures / case["file"]
        check(hashlib.sha256(path.read_bytes()).hexdigest(), case["file_sha256"], "empreinte CSV")
        parsed = read_csv(path, case["delimiter"])
        check(parsed["headers"], ["region", "code", "date"], "en-têtes")
        check(len(parsed["records"]), case["logical_record_count"], "nombre logique")
        actual = analyze_composite(parsed["records"])
        expected = case["expected"]
        for field in ("duplicate_groups", "invalid_key_logical_numbers", "invalid_date_logical_numbers",
                      "unique_rejected_logical_numbers"):
            check(actual[field], expected[field], field)
        for item in expected["unicode_distinct"]:
            check(actual["transformed_keys"][item["logical_number"]], item["transformed_key"], "clé Unicode")
        print("OK composite_keys", flush=True)
    except (AssertionError, FileRejected, KeyError, OSError, ValueError) as exc:
        failures += 1
        print(f"ÉCHEC composite_keys: {exc}", file=sys.stderr, flush=True)
    total = len(manifest["integer_cases"]) + len(manifest["decimal_cases"]) + 1
    print(f"{total - failures}/{total} cas conformes aux attentes expérimentales")
    print("Cette comparaison ne qualifie pas SPIKE-03 dans son ensemble.")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, AssertionError, json.JSONDecodeError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
