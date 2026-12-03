import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))


@unittest.skipUnless(importlib.util.find_spec("polars"), "Polars is optional for other experiments")
class PressureTest(unittest.TestCase):
    def test_all_fields_and_corrupted_input(self):
        spec = importlib.util.spec_from_file_location("spike03_pressure", SCRIPTS / "spike03_pressure.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.csv"
            module.generate(path, 100)
            fingerprint = module.digest(path)
            result = module.worker(path, 100, fingerprint)
            self.assertEqual((result["rows_verified"], result["columns_verified"], result["distinct_keys"]),
                             (100, 50, 100))
            with path.open("ab") as target:
                target.write(b"corrupt")
            with self.assertRaises(ValueError):
                module.worker(path, 100, fingerprint)


if __name__ == "__main__":
    unittest.main()
