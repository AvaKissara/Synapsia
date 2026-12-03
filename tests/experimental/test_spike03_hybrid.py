import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts" / "experimental"


def run(name, *arguments):
    return subprocess.run([sys.executable, str(SCRIPTS / name), *map(str, arguments)],
                          capture_output=True, check=False)


@unittest.skipUnless(importlib.util.find_spec("polars"), "Polars is optional for other experiments")
class HybridComparisonTest(unittest.TestCase):
    def test_matrix_and_tampered_composite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            csv_path, numeric_path = root / "csv", root / "numeric"
            self.assertEqual(run("spike03_fixtures.py", "--output", csv_path).returncode, 0)
            self.assertEqual(run("spike03_numeric_fixtures.py", "--output", numeric_path).returncode, 0)
            args = ("--fixtures", csv_path, "--numeric-fixtures", numeric_path)
            result = run("spike03_hybrid_compare.py", *args)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            self.assertIn(b"22/22", result.stdout)
            (numeric_path / "composite_keys.csv").write_bytes(b"corrupt")
            self.assertNotEqual(run("spike03_hybrid_compare.py", *args).returncode, 0)

    def test_divergent_oracle_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            import json
            root = Path(directory)
            csv_path, numeric_path = root / "csv", root / "numeric"
            self.assertEqual(run("spike03_fixtures.py", "--output", csv_path).returncode, 0)
            self.assertEqual(run("spike03_numeric_fixtures.py", "--output", numeric_path).returncode, 0)
            manifest_path = numeric_path / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["composite"]["expected"]["duplicate_groups"][0]["logical_numbers"] = [1]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = run("spike03_hybrid_compare.py", "--fixtures", csv_path, "--numeric-fixtures", numeric_path)
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
