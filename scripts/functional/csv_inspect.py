#!/usr/bin/env python3
"""Local CSV inspection using the experimental reference reader's rules."""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experimental"))
from spike03_csv_candidate import (  # noqa: E402
    FileRejected, MAX_BYTES, MAX_COLUMNS, MAX_FIELD_BYTES, MAX_RECORDS,
    check_values, checked_lines,
)


def inspect(path, delimiter):
    if delimiter not in (",", ";"):
        raise FileRejected("unsupported_delimiter")
    if path.stat().st_size > MAX_BYTES:
        raise FileRejected("file_too_large")
    previous_limit = csv.field_size_limit(MAX_FIELD_BYTES + 1)
    try:
        try:
            with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as handle:
                reader = csv.reader(checked_lines(handle), delimiter=delimiter, quotechar='"', doublequote=True, strict=True)
                headers = next(reader, None)
                if headers is None:
                    raise FileRejected("missing_header")
                if not headers:
                    raise FileRejected("invalid_header")
                check_values(headers)
                if len(headers) > MAX_COLUMNS or any(name == "" for name in headers) or len(set(headers)) != len(headers):
                    raise FileRejected("invalid_header")
                preview = []
                count = 0
                empty_counts = [0] * len(headers)
                for values in reader:
                    if not values:
                        raise FileRejected("empty_physical_line")
                    if len(values) != len(headers):
                        raise FileRejected("invalid_width")
                    check_values(values)
                    for index, value in enumerate(values):
                        if value == "":
                            empty_counts[index] += 1
                    count += 1
                    if count > MAX_RECORDS:
                        raise FileRejected("too_many_records")
                    if count <= 20:
                        preview.append({"logicalNumber": count, "values": values})
                profile = [{"emptyCount": empty, "filledCount": count - empty} for empty in empty_counts]
                return {"headers": headers, "recordCount": count, "preview": preview, "profile": profile}
        except UnicodeDecodeError as error:
            raise FileRejected("invalid_utf8") from error
        except csv.Error as error:
            reason = "input_value_too_large" if "field larger than field limit" in str(error) else "invalid_csv"
            raise FileRejected(reason) from error
    finally:
        csv.field_size_limit(previous_limit)


def main():
    if len(sys.argv) != 3:
        return 2
    try:
        result = {"ok": True, **inspect(Path(sys.argv[1]), sys.argv[2])}
    except FileRejected as error:
        result = {"ok": False, "error": error.reason}
    except OSError:
        result = {"ok": False, "error": "file_unreadable"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
