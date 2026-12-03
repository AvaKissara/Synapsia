#!/usr/bin/env python3
"""Experimental eager CSV reader; not the production migration engine."""

import csv
import datetime
import re
from collections import defaultdict
from pathlib import Path


MAX_BYTES = 52_428_800
MAX_FIELD_BYTES = 16_384
MAX_COLUMNS = 50
MAX_RECORDS = 100_000


class FileRejected(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def checked_lines(handle):
    for line in handle:
        # newline="" preserves line endings and exposes lone CR boundaries.
        if line.endswith("\r"):
            raise FileRejected("invalid_line_ending")
        yield line


def check_values(values):
    for value in values:
        if len(value.encode("utf-8")) > MAX_FIELD_BYTES:
            raise FileRejected("input_value_too_large")


def read_csv(path, delimiter):
    path = Path(path)
    if delimiter not in (",", ";"):
        raise ValueError("unsupported delimiter")
    if path.stat().st_size > MAX_BYTES:
        raise FileRejected("file_too_large")
    # csv.field_size_limit is process-global. This single-threaded experiment
    # restores it after reading; production concurrency needs another design.
    old_limit = csv.field_size_limit(MAX_FIELD_BYTES + 1)
    try:
        try:
            with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as handle:
                reader = csv.reader(checked_lines(handle), delimiter=delimiter, quotechar='"',
                                    doublequote=True, strict=True)
                header = next(reader, None)
                if header is None:
                    raise FileRejected("missing_header")
                if not header:
                    raise FileRejected("invalid_header")
                check_values(header)
                if (len(header) > MAX_COLUMNS or any(name == "" for name in header)
                        or len(set(header)) != len(header)):
                    raise FileRejected("invalid_header")
                records = []
                for values in reader:
                    if not values:
                        raise FileRejected("empty_physical_line")
                    if len(values) != len(header):
                        raise FileRejected("invalid_width")
                    check_values(values)
                    if len(records) >= MAX_RECORDS:
                        raise FileRejected("too_many_records")
                    records.append({"logical_number": len(records) + 1, "values": values})
                return {"headers": header, "records": records}
        except UnicodeDecodeError as exc:
            raise FileRejected("invalid_utf8") from exc
        except csv.Error as exc:
            # csv raises this error when its character cap is exceeded. The
            # independent byte check still handles shorter multibyte values.
            reason = "input_value_too_large" if "field larger than field limit" in str(exc) else "invalid_csv"
            raise FileRejected(reason) from exc
    finally:
        csv.field_size_limit(old_limit)


def valid_iso_date(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value, flags=re.ASCII):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def analyze_fixture_keys(records):
    """Test-only fixed mapping: trim key and validate YYYY-MM-DD separately."""
    groups = defaultdict(list)
    invalid_dates = []
    invalid_keys = []
    for record in records:
        number = record["logical_number"]
        key, value = record["values"]
        transformed = key.strip()
        if transformed:
            groups[transformed].append(number)
        else:
            invalid_keys.append(number)
        if not valid_iso_date(value):
            invalid_dates.append(number)
    duplicates = [{"transformed_key": key, "logical_numbers": numbers}
                  for key, numbers in sorted(groups.items()) if len(numbers) > 1]
    duplicate_lines = {number for group in duplicates for number in group["logical_numbers"]}
    return {"duplicate_groups": duplicates, "invalid_date_logical_numbers": invalid_dates,
            "unique_rejected_logical_numbers": sorted(duplicate_lines | set(invalid_dates) | set(invalid_keys))}
