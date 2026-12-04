import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_global_batches", SCRIPTS / "spike03_global_batches.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class GlobalBatchesTest(unittest.TestCase):
    def test_scenario(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_global_batches.py")],
                                capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertIn(b"1 192", result.stdout)

    def test_global_analysis_blocks_duplicate_in_first_batch(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.csv"
            module.build_fixture(path)
            records = module.read_csv(path, ",")["records"]
            partial = module.analyze_composite(records[:100])
            complete = module.analyze_composite(records)
            self.assertIn(1, module.plan_batches(records[:100], partial, 100)[0])
            self.assertNotIn(1, module.plan_batches(records, complete, 100)[0])
            self.assertEqual(complete["duplicate_groups"], module.GROUPS)
            self.assertEqual(len(complete["unique_rejected_logical_numbers"]), 13)


if __name__ == "__main__":
    unittest.main()
