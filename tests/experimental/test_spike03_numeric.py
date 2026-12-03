import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts" / "experimental"


def run_script(name, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / name), *map(str, args)],
                          cwd=ROOT, capture_output=True, check=False)


class NumericFixturesTest(unittest.TestCase):
    def test_comparison_and_independent_fixture_properties(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.assertEqual(run_script("spike03_numeric_fixtures.py", "--output", path).returncode, 0)
            manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
            with (path / "composite_keys.csv").open(encoding="utf-8", newline="") as source:
                rows = list(csv.reader(source))
            self.assertEqual(len(rows), 103)
            self.assertEqual(rows[1], [" FR ", "001", "2026-01-01"])
            self.assertEqual(rows[101], ["FR", "1", "invalid-date"])
            self.assertNotEqual(rows[4][0], rows[6][0])
            self.assertEqual(manifest["composite"]["expected"]["unique_rejected_logical_numbers"],
                             [1, 2, 3, 5, 101])
            result = run_script("spike03_numeric_compare.py", "--fixtures", path)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            self.assertIn(b"23/23", result.stdout)

    def test_tampering_is_rejected_and_generator_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.assertEqual(run_script("spike03_numeric_fixtures.py", "--output", path).returncode, 0)
            fixture = path / "composite_keys.csv"
            fixture.write_bytes(b"modified\n")
            self.assertNotEqual(run_script("spike03_numeric_compare.py", "--fixtures", path).returncode, 0)
            self.assertNotEqual(run_script("spike03_numeric_fixtures.py", "--output", path).returncode, 0)
            self.assertEqual(fixture.read_bytes(), b"modified\n")


if __name__ == "__main__":
    unittest.main()
