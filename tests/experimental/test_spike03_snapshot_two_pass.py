import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_snapshot_two_pass", SCRIPTS / "spike03_snapshot_two_pass.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SnapshotTwoPassTest(unittest.TestCase):
    def test_scenario(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_snapshot_two_pass.py")],
                                capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertIn(b"OK Seconde passe", result.stdout)

    def test_second_pass_uses_supplied_snapshot_and_checks_identity(self):
        identity = {"source_sha256": module.sha(module.ORIGINAL), "revision": "1"}
        artifact = module.first_pass(module.ORIGINAL, identity)
        with patch.object(Path, "read_bytes", side_effect=AssertionError("source reopened")):
            result = module.second_pass(module.ORIGINAL, identity, artifact)
        self.assertEqual(result["duplicate_references"], [1, 3])
        with self.assertRaises(module.Rejected):
            module.second_pass(module.MODIFIED, identity, artifact)
        with self.assertRaises(module.Rejected):
            module.second_pass(module.ORIGINAL, dict(identity, revision="2"), artifact)


if __name__ == "__main__":
    unittest.main()
