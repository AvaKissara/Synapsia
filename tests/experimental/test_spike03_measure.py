import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))


@unittest.skipUnless(importlib.util.find_spec("polars"), "Polars is optional for other experiments")
class MeasurementTest(unittest.TestCase):
    def test_duplicates_and_changed_input(self):
        spec = importlib.util.spec_from_file_location("spike03_measure", SCRIPTS / "spike03_measure.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.csv"
            module.generate(path, 2000, "duplicates")
            fingerprint = module.digest(path)
            result = module.worker(path, 2000, "duplicates", fingerprint)
            self.assertEqual((result["duplicate_groups"], result["duplicate_rows"]), (1000, 2000))
            with path.open("ab") as target:
                target.write(b"corrupt")
            with self.assertRaises(ValueError):
                module.worker(path, 2000, "duplicates", fingerprint)


if __name__ == "__main__":
    unittest.main()
