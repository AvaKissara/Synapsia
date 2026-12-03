import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "experimental" / "spike03_transform_limits.py"
spec = importlib.util.spec_from_file_location("spike03_transform_limits", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class TrackedString(str):
    def replace(self, *args):
        raise AssertionError("replace must not be called for excessive output")


class TransformLimitsTest(unittest.TestCase):
    def test_scenario_matrix(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertIn(b"18/18", result.stdout)

    def test_replace_rejected_before_output_allocation(self):
        value = TrackedString("x" * 4097)
        with self.assertRaises(module.Rejected) as error:
            module.apply(value, module.prepare([("replace", "x", "y" * 16)]))
        self.assertEqual(error.exception.reason, "value_too_large")

    def test_exact_content_and_configuration_preflight(self):
        operations = module.prepare([("replace", "é", "abc"), ("append", "!")])
        self.assertEqual(module.apply("éé", operations), "abcabc!")
        with self.assertRaises(module.Rejected) as error:
            module.prepare([("append", "x"), ("append", "y" * 16385)])
        self.assertEqual(error.exception.reason, "configuration")


if __name__ == "__main__":
    unittest.main()
