import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_concurrent_publish", SCRIPTS / "spike03_concurrent_publish.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ConcurrentPublicationTest(unittest.TestCase):
    def test_synchronized_processes(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_concurrent_publish.py")],
                                capture_output=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(result.stdout.count(b"CAS "), 3)

    def test_unknown_published_bytes_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "artifact.json"
            destination.write_bytes(b"corrupt")
            output = io.StringIO()
            with patch("sys.stdin", io.StringIO("GO\n")), contextlib.redirect_stdout(output):
                module.publish(root, "A", "rev-1")
            self.assertIn("CONFLICT", output.getvalue())
            self.assertEqual(destination.read_bytes(), b"corrupt")


if __name__ == "__main__":
    unittest.main()
