import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "experimental"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("spike03_artifact_identity", SCRIPTS / "spike03_artifact_identity.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ArtifactIdentityTest(unittest.TestCase):
    def test_scenario(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "spike03_artifact_identity.py")],
                                capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertIn(b"file_sha256", result.stdout)

    def test_partial_never_replaces_previously_published_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            data = b"id\n1\n"
            source = path / "source.csv"
            source.write_bytes(data)
            metadata = {"delimiter": ",", "file_sha256": module.sha(data), "revision": "1"}
            module.build_artifact(path, metadata, data)
            existing = (path / "artifact.json").read_bytes()
            module.build_artifact(path, metadata, data, interrupt=True)
            self.assertEqual((path / "artifact.json").read_bytes(), existing)
            self.assertEqual(module.load_artifact(path, metadata, source)["records"][0]["values"], ["1"])
            (path / "artifact.json").write_bytes(b"{")
            with self.assertRaises(module.Rejected):
                module.load_artifact(path, metadata, source)


if __name__ == "__main__":
    unittest.main()
