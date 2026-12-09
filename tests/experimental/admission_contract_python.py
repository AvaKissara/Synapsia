"""Compare les exemples synthétiques au schéma Draft 2020-12."""
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "contracts/schemas/experimental/admission-command-v1.schema.json"
CASES = ROOT / "contracts/examples/experimental/admission-command-v1-cases.json"


def main():
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    if not cases:
        raise ValueError("Aucun cas fourni")
    failures = 0
    for case in cases:
        actual = validator.is_valid(case["value"])
        if actual != case["valid"]:
            print(f"DIVERGENCE {case['name']} : attendu={case['valid']} observé={actual}")
            failures += 1
        else:
            print(f"OK {case['name']}")
    values = json.loads('{"a":"\\u00e9","b":"e\\u0301"}')
    if values["a"] != "\u00e9" or values["b"] != "e\u0301" or values["a"] == values["b"]:
        print("DIVERGENCE formes Unicode après lecture JSON")
        failures += 1
    else:
        print("OK formes Unicode distinctes après lecture JSON")
    print(f"{len(cases)} cas examinés ; {failures} divergence(s).")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ÉCHEC / NON CONCLUANT : {error}", file=sys.stderr)
        sys.exit(2)
