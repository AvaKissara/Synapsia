import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_disk_recovery", SCRIPTS / "spike03_disk_recovery.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DiskRecoveryTest(unittest.TestCase):
    def test_interruption_matrix(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_disk_recovery.py")],
                                capture_output=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(result.stdout.count(b"CAS "), 4)

    def test_existing_corrupt_artifact_is_not_rebuilt_silently(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "source.csv").write_bytes(module.ORIGINAL)
            module.publish_snapshot(root)
            (root / "artifact.json").write_bytes(b"not json")
            with self.assertRaises(module.Rejected):
                module.resume_worker(root)
            self.assertEqual((root / "artifact.json").read_bytes(), b"not json")

    def test_rebuild_refuses_changed_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "source.csv").write_bytes(b"changed")
            with self.assertRaises(module.Rejected):
                module.resume_worker(root)
            self.assertFalse((root / "snapshot.csv").exists())


if __name__ == "__main__":
    unittest.main()
