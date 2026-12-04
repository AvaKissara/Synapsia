#!/usr/bin/env python3
"""Synthetic global duplicate analysis followed by simulated batch selection."""

import csv
import sys
import tempfile
from pathlib import Path

from spike03_csv_candidate import FileRejected, read_csv
from spike03_numeric_candidate import analyze_composite


ROWS = 1205
GROUPS = [
    {"transformed_key": ["A", "1"], "logical_numbers": [1, 501, 1001, 1201]},
    {"transformed_key": ["B", "2"], "logical_numbers": [100, 600, 1100]},
    {"transformed_key": ["C", "3"], "logical_numbers": [500, 1000, 1200]},
]
INVALID_KEYS = [99, 1002]
INVALID_DATES = [501, 750, 1100]
REJECTED = [1, 99, 100, 500, 501, 600, 750, 1000, 1001, 1002, 1100, 1200, 1201]


def build_fixture(path):
    special = {
        1: (" A ", "001", "2026-01-01"), 501: ("A", "+1", "invalid-date"),
        1001: ("A", "1", "2026-01-01"), 1201: ("A", "1", "2026-01-01"),
        100: ("B", "2", "2026-01-01"), 600: (" B ", "02", "2026-01-01"),
        1100: ("B", "2", "invalid-date"),
        500: ("C", "3", "2026-01-01"), 1000: ("C", "3", "2026-01-01"),
        1200: (" C ", "+3", "2026-01-01"),
        99: ("A", "invalid", "2026-01-01"), 1002: ("", "1", "2026-01-01"),
        750: ("UNIQUE", "750", "invalid-date"),
        5: ("é", "2", "2026-01-01"), 6: ("e\u0301", "2", "2026-01-01"),
    }
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["region", "code", "date"])
        for number in range(1, ROWS + 1):
            writer.writerow(special.get(number, (f"U{number:04d}", str(number), "2026-01-01")))


def plan_batches(records, analysis, batch_size):
    rejected = set(analysis["unique_rejected_logical_numbers"])
    return [[record["logical_number"] for record in records[start:start + batch_size]
             if record["logical_number"] not in rejected]
            for start in range(0, len(records), batch_size)]


def require(condition, label):
    if not condition:
        raise AssertionError(label)
    print("OK", label, flush=True)


def main():
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-global-") as temporary:
        path = Path(temporary) / "fixture.csv"
        build_fixture(path)
        parsed = read_csv(path, ",")
        records = parsed["records"]
        require(parsed["headers"] == ["region", "code", "date"] and len(records) == ROWS,
                "Lecture de 1 205 enregistrements logiques")
        analysis = analyze_composite(records)
        require(analysis["duplicate_groups"] == GROUPS, "Trois groupes de doublons retrouvés sur tout le fichier")
        require(analysis["invalid_key_logical_numbers"] == INVALID_KEYS,
                "Les clés non transformables sont rejetées sans regroupement")
        require(analysis["invalid_date_logical_numbers"] == INVALID_DATES,
                "Les dates invalides sont repérées, y compris dans les doublons")
        require(analysis["unique_rejected_logical_numbers"] == REJECTED,
                "Les motifs multiples ne comptent chaque ligne rejetée qu'une fois")
        require(analysis["transformed_keys"][5] == ["é", "2"]
                and analysis["transformed_keys"][6] == ["e\u0301", "2"],
                "Les deux formes Unicode restent distinctes")
        # This is simulated selection only; no database or insertion is performed.
        for batch_size in (100, 500, 1000):
            batches = plan_batches(records, analysis, batch_size)
            selected = [number for batch in batches for number in batch]
            expected = [number for number in range(1, ROWS + 1) if number not in REJECTED]
            require(selected == expected and len(batches) == (ROWS + batch_size - 1) // batch_size,
                    f"Lots de {batch_size} : toutes les occurrences rejetées avant sélection simulée")
        require(len(REJECTED) == 13 and len(selected) == 1192,
                "Bilan simulé : 13 lignes rejetées distinctes et 1 192 lignes sélectionnées")
    print("Analyse expérimentale sans insertion ; SPIKE-03 reste non qualifié.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, FileRejected, csv.Error) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
