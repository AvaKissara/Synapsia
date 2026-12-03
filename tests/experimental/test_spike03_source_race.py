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
spec = importlib.util.spec_from_file_location("spike03_source_race", SCRIPTS / "spike03_source_race.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SourceRaceTest(unittest.TestCase):
    def test_controlled_modifications(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_source_race.py")],
                                capture_output=True, check=False, timeout=40)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertIn(b"CAS 1", result.stdout)
        self.assertIn(b"CAS 2", result.stdout)
        self.assertIn(b"OK Aucun", result.stdout)

    def test_missing_source_check_is_detected(self):
        with tempfile.TemporaryDirectory() as temporary, contextlib.redirect_stdout(io.StringIO()):
            with patch.object(module, "capture", return_value=module.ORIGINAL):
                with self.assertRaises(AssertionError):
                    module.scenario(Path(temporary), "before_publish")


if __name__ == "__main__":
    unittest.main()
