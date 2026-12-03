import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "experimental" / "spike03_fixtures.py"
COMPARE = ROOT / "scripts" / "experimental" / "spike03_compare.py"


class FixtureTests(unittest.TestCase):
    def generate(self, directory):
        return subprocess.run([sys.executable, str(SCRIPT), "--output", str(directory)],
                              capture_output=True, check=False)

    def test_deterministic_generation_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            a, b = Path(first), Path(second)
            self.assertEqual(self.generate(a).returncode, 0)
            self.assertEqual(self.generate(b).returncode, 0)
            self.assertEqual({p.name: p.read_bytes() for p in a.iterdir()},
                             {p.name: p.read_bytes() for p in b.iterdir()})
            self.assertEqual(self.generate(a).returncode, 0)
            (a / "bom_semicolon.csv").write_bytes(b"not a fixture")
            (a / "header_only.csv").unlink()
            self.assertNotEqual(self.generate(a).returncode, 0)
            self.assertEqual((a / "bom_semicolon.csv").read_bytes(), b"not a fixture")
            self.assertFalse((a / "header_only.csv").exists())

    def test_known_values_and_global_duplicate_fixture(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(self.generate(root).returncode, 0)
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            cases = {case["id"]: case for case in manifest["cases"]}
            for case in cases.values():
                self.assertEqual(hashlib.sha256((root / case["file"]).read_bytes()).hexdigest(), case["file_sha256"])
            multiline = list(csv.reader(io.StringIO((root / "multiline_crlf.csv").read_bytes().decode("utf-8"), newline="")))
            self.assertEqual(multiline, [["id", "note"], ["1", 'Ligne 1\r\nLigne "2"'], ["2", "fin"]])
            data = list(csv.reader(io.StringIO((root / "global_duplicates.csv").read_text(encoding="utf-8"))))[1:]
            self.assertEqual(len(data), 102)
            self.assertEqual([n for n, row in enumerate(data, 1) if row[0].strip() == "A"], [1, 101])
            self.assertEqual(data[100][1], "invalid-date")
            self.assertNotEqual(data[1][0], data[2][0])
            self.assertEqual(cases["global_duplicates"]["expected"]["unique_rejected_logical_numbers"], [1, 101])
            with self.assertRaises(UnicodeDecodeError):
                (root / "invalid_utf8.csv").read_bytes().decode("utf-8", errors="strict")

    def test_quoted_boundary_values_are_measured_after_csv_decoding(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(self.generate(root).returncode, 0)
            cases = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["cases"]
            boundaries = [case for case in cases if "logical_value_utf8_bytes" in case["expected"]]
            self.assertEqual(len(boundaries), 8)
            for case in boundaries:
                rows = list(csv.reader(io.StringIO((root / case["file"]).read_text(encoding="utf-8"))))
                value = rows[0][0] if case["expected"]["location"] == "header" else rows[1][0]
                self.assertEqual(len(value.encode("utf-8")), case["expected"]["logical_value_utf8_bytes"])
                self.assertEqual(hashlib.sha256(value.encode("utf-8")).hexdigest(),
                                 case["expected"]["logical_value_sha256"])

    def test_candidate_comparison_rejects_modified_fixture(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(self.generate(root).returncode, 0)
            command = [sys.executable, str(COMPARE), "--fixtures", str(root)]
            self.assertEqual(subprocess.run(command, capture_output=True, check=False).returncode, 0)
            (root / "bom_semicolon.csv").write_bytes(b"id;nom\n1;changed\n")
            self.assertNotEqual(subprocess.run(command, capture_output=True, check=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
