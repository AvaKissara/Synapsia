import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_published_integrity", SCRIPTS / "spike03_published_integrity.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PublishedIntegrityTest(unittest.TestCase):
    def test_scenario(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_published_integrity.py")],
                                capture_output=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertIn(b"CAS 1", result.stdout)
        self.assertIn(b"CAS 2", result.stdout)

    def test_outer_digest_detects_payload_and_inner_digest_changed_together(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "artifact.json"
            original = module.artifact("rev-1")
            changed = json.loads(original)
            changed["result"]["duplicate_groups"]["A"] = [1]
            changed["result_sha256"] = module.sha(module.canonical(changed["result"]))
            path.write_bytes(module.canonical(changed))
            with self.assertRaises(module.Rejected):
                module.capture_verified(path, module.sha(original))

    def test_active_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pending = root / "A.pending"
            pending.write_bytes(b"data")
            self.assertEqual(module.cleanup_pending(root, "A", Mock(poll=Mock(return_value=None))), "active")
            self.assertTrue(pending.exists())


if __name__ == "__main__":
    unittest.main()
