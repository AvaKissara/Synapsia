#!/usr/bin/env python3
"""Generate deterministic synthetic CSV fixtures and hand-specified expectations."""

import argparse
import hashlib
import json
import sys
from pathlib import Path


DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / ".local" / "spike03" / "fixtures"
LIMIT = 16_384


def digest(data):
    return hashlib.sha256(data).hexdigest()


def quoted(value):
    """Construct fixture bytes directly; this is not a CSV parser or oracle."""
    return '"' + value.replace('"', '""') + '"'


def fixtures():
    files = {}
    cases = []

    def add(name, content, expected, delimiter=","):
        filename = name + ".csv"
        files[filename] = content
        cases.append({"id": name, "file": filename, "file_sha256": digest(content),
                      "revision_id": "revision_" + name, "delimiter": delimiter,
                      "encoding": "utf-8-sig", "header": True, "expected": expected})

    add("bom_semicolon", b'\xef\xbb\xbfid;nom\r\n1;Alice\r\n2;"B;C"\r\n',
        {"status": "accept", "headers": ["id", "nom"],
         "records": [{"logical_number": 1, "values": ["1", "Alice"]},
                     {"logical_number": 2, "values": ["2", "B;C"]}]}, ";")
    add("multiline_crlf", b'id,note\r\n1,"Ligne 1\r\nLigne ""2"""\r\n2,fin',
        {"status": "accept", "headers": ["id", "note"],
         "records": [{"logical_number": 1, "values": ["1", 'Ligne 1\r\nLigne "2"']},
                     {"logical_number": 2, "values": ["2", "fin"]}]})
    add("header_only", b"id,nom\n", {"status": "accept", "headers": ["id", "nom"], "records": []})
    add("empty_fields", b"id,nom\n1,\n,Nom\n", {"status": "accept", "headers": ["id", "nom"],
         "records": [{"logical_number": 1, "values": ["1", ""]},
                     {"logical_number": 2, "values": ["", "Nom"]}]})
    add("empty_file", b"", {"status": "reject_file", "reason": "missing_header"})
    add("bom_only", b"\xef\xbb\xbf", {"status": "reject_file", "reason": "missing_header"})
    add("duplicate_header", b"id,id\n1,2\n", {"status": "reject_file", "reason": "invalid_header"})
    add("empty_header", b"id,\n1,2\n", {"status": "reject_file", "reason": "invalid_header"})
    add("bad_width", b"id,nom\n1,Alice,extra\n", {"status": "reject_file", "reason": "invalid_width"})
    add("empty_physical_line", b"id,nom\n1,Alice\n\n2,Bob\n",
        {"status": "reject_file", "reason": "empty_physical_line"})
    add("unterminated_quote", b'id,nom\n1,"Alice\n', {"status": "reject_file", "reason": "invalid_csv"})
    add("invalid_utf8", b"id,nom\n1,\xff\n", {"status": "reject_file", "reason": "invalid_utf8"})

    # Lengths are those of logical decoded values, not the quoted CSV spelling.
    for kind in ("field", "header"):
        for encoding in ("ascii", "multibyte"):
            for size in (LIMIT, LIMIT + 1):
                value = (("a" * (LIMIT - 1) + '"') if encoding == "ascii"
                         else ("é" * 8190 + '"' + "xxx"))
                if size == LIMIT + 1:
                    value += "x"
                raw = value.encode("utf-8")
                assert len(raw) == size
                spelling = quoted(value)
                content = (("value\n" + spelling + "\n") if kind == "field"
                           else (spelling + "\nok\n")).encode("utf-8")
                expected = {"status": "accept" if size == LIMIT else "reject_file",
                            "logical_value_utf8_bytes": size, "logical_value_sha256": digest(raw),
                            "location": kind}
                if size > LIMIT:
                    expected["reason"] = "input_value_too_large"
                else:
                    expected["logical_record_count"] = 1
                add(f"{kind}_{encoding}_{size}", content, expected)

    # Reference results below are specified directly, not derived by parsing.
    records = ["key,date", " A ,2026-01-01", "é,2026-01-01", "e\u0301,2026-01-01"]
    records.extend(f"K{number:04d},2026-01-01" for number in range(4, 101))
    records.extend(["A,invalid-date", "K0102,2026-01-01"])
    content = ("\n".join(records) + "\n").encode("utf-8")
    add("global_duplicates", content,
        {"status": "accept", "headers": ["key", "date"], "logical_record_count": 102,
         "key_operations": ["trim"], "text_equality": "exact_unicode_no_implicit_normalization",
         "duplicate_groups": [{"transformed_key": "A", "logical_numbers": [1, 101]}],
         "invalid_date_logical_numbers": [101],
         "unicode_distinct": [{"logical_number": 2, "key": "é"},
                              {"logical_number": 3, "key": "e\u0301"}],
         "unique_rejected_logical_numbers": [1, 101], "example_batch_size": 100})

    manifest = {"version": 1, "description": "Attendus synthétiques explicites pour SPIKE-03 ; pas une implémentation CSV.",
                "input_limit_utf8_bytes": LIMIT, "cases": cases}
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    generated = fixtures()
    args.output.mkdir(parents=True, exist_ok=True)
    # Refuse to overwrite any changed file, checking the full set before writing.
    for name, content in generated.items():
        path = args.output / name
        if path.exists() and (not path.is_file() or path.read_bytes() != content):
            raise RuntimeError(f"Fichier existant différent : {path}")
    for name, content in generated.items():
        path = args.output / name
        if not path.exists():
            path.write_bytes(content)
    print(f"{len(generated) - 1} fichiers CSV synthétiques et un manifeste : {args.output}")
    print("Attendus déclaratifs préparés ; aucun moteur CSV ou test SPIKE-03 n'a encore été qualifié.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        print(f"ÉCHEC : {exc}", file=sys.stderr)
        sys.exit(1)
