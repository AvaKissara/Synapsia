#!/usr/bin/env python3
"""Experimental Python CSV validation followed by Polars global key grouping."""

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
from spike03_csv_candidate import FileRejected, read_csv, valid_iso_date
from spike03_numeric_candidate import ValueRejected, parse_integer
from spike03_numeric_compare import DEFAULT_FIXTURES as NUMERIC_FIXTURES


def as_frame(records, columns):
    # Explicit schema preserves column names and empty strings, including for no rows.
    values = {name: [record["values"][i] for record in records] for i, name in enumerate(columns)}
    values["__logical_number"] = [record["logical_number"] for record in records]
    return pl.DataFrame(values, schema={**{name: pl.String for name in columns}, "__logical_number": pl.Int64})


def duplicate_groups(frame, keys):
    grouped = (frame.group_by(keys).agg(pl.col("__logical_number").sort())
               .filter(pl.col("__logical_number").list.len() > 1))
    result = []
    for row in grouped.iter_rows(named=True):
        value = [row[key] for key in keys]
        result.append({"transformed_key": value[0] if len(keys) == 1 else value,
                       "logical_numbers": row["__logical_number"]})
    return sorted(result, key=lambda group: group["transformed_key"])


def check_simple(records, expected):
    frame = as_frame(records, ["key", "date"]).with_columns(pl.col("key").str.strip_chars())
    groups = duplicate_groups(frame.filter(pl.col("key") != ""), ["key"])
    invalid_dates = [row["__logical_number"] for row in frame.iter_rows(named=True)
                     if not valid_iso_date(row["date"])]
    invalid_keys = [row["__logical_number"] for row in frame.iter_rows(named=True) if not row["key"]]
    rejected = sorted(set(invalid_keys + invalid_dates + [n for group in groups for n in group["logical_numbers"]]))
    check(groups, expected["duplicate_groups"], "doublons simples")
    check(invalid_dates, expected["invalid_date_logical_numbers"], "dates invalides")
    check(rejected, expected["unique_rejected_logical_numbers"], "rejets uniques")
    for item in expected["unicode_distinct"]:
        check(records[item["logical_number"] - 1]["values"][0], item["key"], "Unicode")


def check_composite(root):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    check(manifest["version"], 1, "version numérique")
    case = manifest["composite"]
    if Path(case["file"]).name != case["file"]:
        raise ValueError("chemin de fixture invalide")
    path = root / case["file"]
    check(hashlib.sha256(path.read_bytes()).hexdigest(), case["file_sha256"], "empreinte composite")
    parsed = read_csv(path, case["delimiter"])
    check(parsed["headers"], ["region", "code", "date"], "en-têtes composites")
    records = parsed["records"]
    check(len(records), case["logical_record_count"], "nombre composite")
    keys, invalid_keys, invalid_dates = [], [], []
    for record in records:
        number = record["logical_number"]
        region, code, date = record["values"]
        try:
            region = region.strip()
            if not region:
                raise ValueRejected("invalid_key")
            code = str(parse_integer(code))
            keys.append({"region": region, "code": code, "__logical_number": number})
        except ValueRejected:
            invalid_keys.append(number)
        if not valid_iso_date(date):
            invalid_dates.append(number)
    frame = pl.DataFrame(keys, schema={"region": pl.String, "code": pl.String, "__logical_number": pl.Int64})
    groups = duplicate_groups(frame, ["region", "code"])
    expected = case["expected"]
    check(groups, expected["duplicate_groups"], "doublons composites")
    check(invalid_keys, expected["invalid_key_logical_numbers"], "clés invalides")
    check(invalid_dates, expected["invalid_date_logical_numbers"], "dates invalides")
    rejected = sorted(set(invalid_keys + invalid_dates + [n for group in groups for n in group["logical_numbers"]]))
    check(rejected, expected["unique_rejected_logical_numbers"], "rejets uniques composites")
    by_number = {row["__logical_number"]: [row["region"], row["code"]] for row in keys}
    for item in expected["unicode_distinct"]:
        check(by_number[item["logical_number"]], item["transformed_key"], "Unicode composite")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--numeric-fixtures", type=Path, default=NUMERIC_FIXTURES)
    args = parser.parse_args()
    manifest = json.loads((args.fixtures / "manifest.json").read_text(encoding="utf-8"))
    check(manifest["version"], 1, "version du manifeste")
    print(f"Polars {pl.__version__} ; validation CSV Python puis groupement Polars")
    for case in manifest["cases"]:
        run_case(args.fixtures, case)
        if case["expected"]["status"] == "accept":
            parsed = read_csv(args.fixtures / case["file"], case["delimiter"])
            # Generated fixtures have no reserved column; fail rather than overwrite it.
            if "__logical_number" in parsed["headers"]:
                raise ValueError("nom de colonne réservé dans ce prototype")
            frame = as_frame(parsed["records"], parsed["headers"])
            observed = [{"logical_number": row[-1], "values": list(row[:-1])} for row in frame.iter_rows()]
            check(observed, parsed["records"], "données transmises à Polars")
            if case["id"] == "global_duplicates":
                check_simple(parsed["records"], case["expected"])
        print("OK", case["id"], flush=True)
    check_composite(args.numeric_fixtures)
    print("OK composite_keys")
    print(f"{len(manifest['cases']) + 1}/{len(manifest['cases']) + 1} cas conformes aux attentes expérimentales")
    print("Prototype en mémoire ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, AssertionError, IndexError, TypeError, FileRejected, pl.exceptions.PolarsError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
