import importlib.util
import io
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch


PATH = Path(__file__).resolve().parents[2] / 'scripts' / 'functional' / 'test_target_comparison.py'
SPEC = importlib.util.spec_from_file_location('target_comparison_helper', PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class TargetComparisonRequestTests(unittest.TestCase):
    def test_error_without_body_preserves_status(self):
        error = urllib.error.HTTPError('http://127.0.0.1/test', 403, 'Forbidden', {}, io.BytesIO(b''))
        with patch.object(MODULE.urllib.request, 'urlopen', side_effect=error):
            self.assertEqual(MODULE.request('http://127.0.0.1', 'GET', '/test'), (403, None))

    def test_error_with_json_preserves_payload(self):
        error = urllib.error.HTTPError('http://127.0.0.1/test', 409, 'Conflict', {}, io.BytesIO(b'{"error":"test"}'))
        with patch.object(MODULE.urllib.request, 'urlopen', side_effect=error):
            self.assertEqual(MODULE.request('http://127.0.0.1', 'GET', '/test'), (409, {'error': 'test'}))
