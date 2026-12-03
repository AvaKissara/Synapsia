import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_trusted_receipt", SCRIPTS / "spike03_trusted_receipt.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class TrustedReceiptTest(unittest.TestCase):
    def test_interruption_and_restart_scenarios(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_trusted_receipt.py")],
                                capture_output=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(result.stdout.count(b"CAS "), 2)

    def test_conflicting_registration_cannot_replace_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "artifact.json").write_bytes(module.EXPECTED)
            module.register(root, "rev-1", module.sha(module.EXPECTED))
            with self.assertRaises(module.Rejected):
                module.register(root, "rev-1", module.sha(b"other"))
            self.assertEqual(module.load(root, "rev-1")["duplicate_references"], [1, 3])

    def test_missing_receipt_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "artifact.json").write_bytes(module.EXPECTED)
            with self.assertRaises(module.Rejected):
                module.load(root, "rev-1")


if __name__ == "__main__":
    unittest.main()
