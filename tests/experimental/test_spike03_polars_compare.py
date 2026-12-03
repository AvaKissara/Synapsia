import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts" / "experimental"


@unittest.skipUnless(importlib.util.find_spec("polars"), "Polars is optional for other experiments")
class PolarsComparisonTest(unittest.TestCase):
    def test_comparison_reports_divergences_and_checks_fixture_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            generated = subprocess.run([sys.executable, str(SCRIPTS / "spike03_fixtures.py"), "--output", str(path)],
                                       capture_output=True, check=False)
            self.assertEqual(generated.returncode, 0)
            command = [sys.executable, str(SCRIPTS / "spike03_polars_compare.py"), "--fixtures", str(path)]
            result = subprocess.run(command, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            self.assertIn(b"DIVERGENCE duplicate_header", result.stdout)
            self.assertIn(b"CONFORME global_duplicates", result.stdout)
            self.assertIn(b"motif non compar", result.stdout)
            (path / "bom_semicolon.csv").write_bytes(b"corrupt")
            result = subprocess.run(command, capture_output=True, check=False)
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
