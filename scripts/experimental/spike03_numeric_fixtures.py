#!/usr/bin/env python3
"""Generate manually specified composite-key and numeric test expectations."""

import argparse
import hashlib
import json
import sys
from pathlib import Path


DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / ".local" / "spike03" / "numeric"


def fixtures():
    # Expected strings deliberately avoid JSON precision loss for 64-bit values.
    integers = [
        {"input": "0", "expected": "0"},
        {"input": "+00042", "expected": "42"},
        {"input": "-9223372036854775808", "expected": "-9223372036854775808"},
        {"input": "9223372036854775807", "expected": "9223372036854775807"},
        {"input": "-9223372036854775809", "expected_error": "out_of_range"},
        {"input": "9223372036854775808", "expected_error": "out_of_range"},
        {"input": " 42", "expected_error": "invalid_format"},
        {"input": "4.2", "expected_error": "invalid_format"},
        {"input": "١٢", "expected_error": "invalid_format"},
        {"input": "", "expected_error": "invalid_format"},
    ]
    decimals = [
        {"input": "0", "separator": ".", "expected": "0.00"},
        {"input": "+12.30", "separator": ".", "expected": "12.30"},
        {"input": "12.300", "separator": ".", "expected": "12.30"},
        {"input": "-999.99", "separator": ".", "expected": "-999.99"},
        {"input": "999.99", "separator": ".", "expected": "999.99"},
        {"input": "12,30", "separator": ",", "expected": "12.30"},
        {"input": "1000.00", "separator": ".", "expected_error": "out_of_range"},
        {"input": "12.301", "separator": ".", "expected_error": "inexact_scale"},
        {"input": "1e2", "separator": ".", "expected_error": "invalid_format"},
        {"input": "1,000.00", "separator": ".", "expected_error": "invalid_format"},
        {"input": " 12.30", "separator": ".", "expected_error": "invalid_format"},
        {"input": "12,30", "separator": ".", "expected_error": "invalid_format"},
    ]
    rows = ["region,code,date", " FR ,001,2026-01-01", "FR,x,2026-01-01", ",2,2026-01-01",
            "é,2,2026-01-01", "FR,999,invalid-date", "e\u0301,2,2026-01-01"]
    rows.extend(f"K{number:04d},{number},2026-01-01" for number in range(7, 101))
    rows.extend(["FR,1,invalid-date", "FR,3,2026-01-01"])
    data = ("\n".join(rows) + "\n").encode("utf-8")
    manifest = {
        "version": 1,
        "integer_type": "signed_64_bit",
        "integer_cases": integers,
        "decimal_type": {"precision": 5, "scale": 2},
        "decimal_cases": decimals,
        "composite": {
            "file": "composite_keys.csv", "file_sha256": hashlib.sha256(data).hexdigest(),
            "delimiter": ",", "logical_record_count": 102, "example_batch_size": 100,
            "expected": {
                "duplicate_groups": [{"transformed_key": ["FR", "1"], "logical_numbers": [1, 101]}],
                "invalid_key_logical_numbers": [2, 3],
                "invalid_date_logical_numbers": [5, 101],
                "unique_rejected_logical_numbers": [1, 2, 3, 5, 101],
                "unicode_distinct": [{"logical_number": 4, "transformed_key": ["é", "2"]},
                                     {"logical_number": 6, "transformed_key": ["e\u0301", "2"]}],
            },
        },
    }
    return {"composite_keys.csv": data,
            "manifest.json": (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    generated = fixtures()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, content in generated.items():
        path = args.output / name
        if path.exists() and (not path.is_file() or path.read_bytes() != content):
            raise RuntimeError(f"Fichier existant différent : {path}")
    for name, content in generated.items():
        path = args.output / name
        if not path.exists():
            path.write_bytes(content)
    print(f"Fixtures numériques et clés composites : {args.output}")
    print("Attendus expérimentaux préparés ; SPIKE-03 reste non qualifié.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        print(f"ÉCHEC : {exc}", file=sys.stderr)
        sys.exit(1)
