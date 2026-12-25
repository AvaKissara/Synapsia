import hashlib
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSPECTOR = ROOT / "scripts" / "functional" / "csv_inspect.py"
FIXTURES = ROOT / "scripts" / "experimental" / "spike03_fixtures.py"
API = ROOT / "apps" / "api" / "Synapsia.Api" / "Synapsia.Api.csproj"


class CsvInspectionTests(unittest.TestCase):
    def test_complete_rejection_details_are_distinct_from_bounded_examples(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = ('id,name\n' + ''.join(f'bad{n},x\n' for n in range(60)) + '7,a\n' * 55).encode()
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'name'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'bigint'}, {'index': 1, 'name': 'name', 'type': 'text'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True, 'fullDetails': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(len(actual['errors']), 50)
            self.assertEqual(len(actual['allErrors']), 60)
            self.assertEqual(len(actual['keyCheck']['groups'][0]['logicalNumbers']), 50)
            self.assertEqual(len(actual['duplicateNumbers']), 55)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 115)
            self.assertNotIn('bad0', json.dumps(actual['allErrors']))

    def test_rejection_details_over_limit_fail_without_partial_result(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = b'a,b\n' + b'x,x\n' * 50001
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['a', 'b'],
                      'columns': [{'index': 0, 'name': 'a', 'type': 'integer'}, {'index': 1, 'name': 'b', 'type': 'integer'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True, 'fullDetails': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), {'ok': False, 'error': 'reject_detail_limit_exceeded'})

    def test_explicit_unicode_case_transform_before_key_checks(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = 'code;label\n Straße ;ÄBC\nSTRASSE;abc\né;É\ne\u0301;E\u0301\n'.encode('utf-8')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ';', 'headers': ['code', 'label'],
                      'columns': [{'index': 0, 'name': 'code', 'type': 'text', 'transform': 'trim_upper'},
                                  {'index': 1, 'name': 'label', 'type': 'text', 'transform': 'lower'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True, 'preview': True}
            def run():
                result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
                return json.loads(result.stdout)
            result = run()
            self.assertEqual(result['keyCheck']['groups'][0]['logicalNumbers'], [1, 2])
            self.assertEqual([item['key'] for item in result['candidates']], ['É', 'E\u0301'])
            self.assertEqual(result['preview'][0]['fields'][0]['after'], 'STRASSE')
            self.assertEqual(result['preview'][0]['fields'][1]['after'], 'äbc')
            config['expectedRuntime'] = {'implementation': 'unknown', 'python': '0.0.0', 'unicode': '0.0.0'}
            self.assertEqual(run()['error'], 'revision_runtime_mismatch')
            config.pop('expectedRuntime')
            config['expectedEngine'] = {'valueCheck': '0' * 64}
            self.assertEqual(run()['error'], 'revision_engine_mismatch')
            config.pop('expectedEngine')
            config['columns'][1]['type'] = 'bigint'
            self.assertEqual(run()['error'], 'invalid_mapping')
            self.assertEqual(path.read_bytes(), data)

    def test_explicit_empty_to_null_and_trim_order(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = b'id,value\n1,\n2,   \n3, x \n'
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'value'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'bigint'}, {'index': 1, 'name': 'value', 'type': 'text', 'transform': 'empty_to_null'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True, 'preview': True}
            def run():
                result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
                return json.loads(result.stdout)
            actual = run()
            self.assertEqual([row['values'][1] for row in actual['candidates']], [None, '   ', ' x '])
            self.assertEqual(actual['preview'][0]['fields'][1]['after'], None)
            self.assertEqual(actual['preview'][0]['fields'][1]['errors'], [])
            config['columns'][1]['transform'] = 'trim_empty_to_null'
            self.assertEqual([row['values'][1] for row in run()['candidates']], [None, None, 'x'])
            config['columns'][1]['type'] = 'integer'
            self.assertEqual(run()['error'], 'invalid_mapping')

    def test_explicit_trim_precedes_conversion_and_composite_key_checks(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = 'region;code;day\n FR ; 01 ; 2024-02-29 \nFR;1;bad\n \u2003 ;2;2024-01-01\né; 3 ;2024-01-01\ne\u0301;3;2024-01-01\n X Y ; 4 ;2024-01-01\n'.encode('utf-8')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ';', 'headers': ['region', 'code', 'day'],
                      'columns': [{'index': 0, 'name': 'region', 'type': 'text', 'transform': 'trim'},
                                  {'index': 1, 'name': 'code', 'type': 'integer', 'transform': 'trim'},
                                  {'index': 2, 'name': 'day', 'type': 'date', 'conversion': 'date_yyyy_mm_dd', 'transform': 'trim'}],
                      'keyStatus': 'checked', 'keyIndices': [0, 1], 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['keyCheck']['duplicateGroups'], 1)
            self.assertEqual(actual['keyCheck']['groups'][0]['logicalNumbers'], [1, 2])
            self.assertEqual(actual['keyCheck']['invalidKeyRows'], 1)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 3)
            self.assertEqual(actual['invalidRows'], 2)
            self.assertEqual([item['key'] for item in actual['candidates']], [['é', 3], ['e\u0301', 3], ['X Y', 4]])
            self.assertNotIn('preview', actual)
            config.update({'preview': True, 'compareTarget': False})
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            sample = json.loads(result.stdout)['preview']
            self.assertEqual((sample[0]['fields'][1]['before'], sample[0]['fields'][1]['after']), (' 01 ', '1'))
            self.assertEqual((sample[1]['fields'][2]['after'], sample[1]['fields'][2]['errors']), (None, ['date_invalid']))
            self.assertEqual(sample[2]['fields'][0]['errors'], ['empty_key'])
            self.assertEqual(path.read_bytes(), data)
            config['columns'][0]['transform'] = 'unknown'
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout)['error'], 'invalid_mapping')

    def test_composite_primary_key_groups_full_tuples_and_partial_failures(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = 'region;code;amount\nFR;001;10\nFR;+1;bad\nFR;2;30\né;2;40\ne\u0301;2;50\n;3;60\nFR;x;70\nFR;02;80\nUS;2;90\n'.encode('utf-8')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ';', 'headers': ['region', 'code', 'amount'],
                      'columns': [{'index': 0, 'name': 'region', 'type': 'text'}, {'index': 1, 'name': 'code', 'type': 'integer'}, {'index': 2, 'name': 'amount', 'type': 'integer'}],
                      'keyStatus': 'checked', 'keyIndices': [1, 0], 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['keyCheck']['type'], 'composite')
            self.assertEqual(actual['keyCheck']['types'], ['integer', 'text'])
            self.assertEqual(actual['keyCheck']['invalidKeyRows'], 2)
            self.assertEqual(actual['keyCheck']['duplicateGroups'], 2)
            self.assertEqual(actual['keyCheck']['duplicateRows'], 4)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 6)
            self.assertEqual(actual['keyCheck']['groups'][0]['logicalNumbers'], [1, 2])
            self.assertEqual(actual['keyCheck']['groups'][1]['logicalNumbers'], [3, 8])
            self.assertEqual([item['key'] for item in actual['candidates']], [[2, 'é'], [2, 'e\u0301'], [2, 'US']])
            self.assertEqual(actual['invalidRows'], 3)

    def test_text_primary_key_exact_unicode_empty_and_duplicates(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = 'id;amount\né;1\ne\u0301;2\né;bad\nABC;4\n;5\nab\x00;6\nABC;7\n abc ;8\n'.encode('utf-8')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ';', 'headers': ['id', 'amount'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'text'}, {'index': 1, 'name': 'amount', 'type': 'integer'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['keyCheck']['type'], 'text')
            self.assertEqual(actual['keyCheck']['duplicateGroups'], 2)
            self.assertEqual(actual['keyCheck']['duplicateRows'], 4)
            self.assertEqual(actual['keyCheck']['invalidKeyRows'], 2)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 6)
            self.assertEqual(actual['keyCheck']['groups'][0]['logicalNumbers'], [1, 3])
            self.assertEqual(actual['keyCheck']['groups'][1]['logicalNumbers'], [4, 7])
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['integer_format', 'empty_key', 'text_nul'])
            self.assertEqual([item['key'] for item in actual['candidates']], ['e\u0301', ' abc '])

    def test_varchar_primary_key_rejects_empty_and_over_length(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = 'id\né\ne\u0301\n🙂\n""\n'.encode('utf-8')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'character varying(1)'}], 'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['keyCheck']['invalidKeyRows'], 2)
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['text_too_long', 'empty_key'])
            self.assertEqual([item['key'] for item in actual['candidates']], ['é', '🙂'])

    def test_exact_decimal_precision_scale_and_separator(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = (b'id;value\n1;0\n2;+12.30\n3;12.300\n4;-999.99\n5;999.99\n'
                    b'6;1000.00\n7;12.301\n8;1e2\n9; 12.30\n10;12,30\n')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ';', 'headers': ['id', 'value'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'bigint'}, {'index': 1, 'name': 'value', 'type': 'numeric(5,2)', 'conversion': 'decimal_dot'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            def run():
                result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
                return json.loads(result.stdout)
            actual = run()
            self.assertEqual(actual['invalidRows'], 5)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 5)
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['decimal_range', 'decimal_scale', 'decimal_format', 'decimal_format', 'decimal_format'])
            self.assertEqual(actual['candidates'][2]['values'], [3, '12.30'])
            self.assertEqual(actual['candidates'][3]['values'], [4, '-999.99'])
            comma = b'id;value\n1;12,300\n2;12.30\n3;0,001\n'
            path.write_bytes(comma)
            config['sha256'] = hashlib.sha256(comma).hexdigest()
            config['columns'][1]['conversion'] = 'decimal_comma'
            actual = run()
            self.assertEqual(actual['candidates'][0]['values'], [1, '12.30'])
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['decimal_format', 'decimal_scale'])

    def test_decimal_maximum_supported_precision_and_zero_scale(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = b'id;value\n1;999999999999.999999\n2;1000000000000.000000\n3;1.0000000\n4;-0.0000001\n'
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ';', 'headers': ['id', 'value'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'bigint'}, {'index': 1, 'name': 'value', 'type': 'numeric(18,6)', 'conversion': 'decimal_dot'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            def run():
                result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
                return json.loads(result.stdout)
            actual = run()
            self.assertEqual([item['values'][1] for item in actual['candidates']], ['999999999999.999999', '1.000000'])
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['decimal_range', 'decimal_scale'])
            zero_scale = b'id;value\n1;999.00\n2;1000\n3;1.1\n'
            path.write_bytes(zero_scale)
            config['sha256'] = hashlib.sha256(zero_scale).hexdigest()
            config['columns'][1]['type'] = 'numeric(3,0)'
            actual = run()
            self.assertEqual(actual['candidates'][0]['values'], [1, '999'])
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['decimal_range', 'decimal_scale'])

    def test_explicit_date_and_boolean_formats(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = (b'id,day,active\n1,2024-02-29,true\n2,0001-01-01,false\n3,9999-12-31,true\n'
                    b'4,2023-02-29,true\n5,20240229,false\n6,0000-01-01,false\n7,2024-01-01,TRUE\n'
                    b'8, 2024-01-01,false\n9,2024-01-01,\n10,2024-13-01,yes\n')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'day', 'active'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'bigint'}, {'index': 1, 'name': 'day', 'type': 'date'}, {'index': 2, 'name': 'active', 'type': 'boolean'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['invalidRows'], 7)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 7)
            self.assertEqual([row['logicalNumber'] for row in actual['errors']], [4, 5, 6, 7, 8, 9, 10])
            self.assertEqual([reason['reason'] for reason in actual['errors'][-1]['reasons']], ['date_invalid', 'boolean_invalid'])
            self.assertEqual(actual['candidates'][0]['values'], [1, '2024-02-29', True])
            self.assertEqual(actual['candidates'][1]['values'], [2, '0001-01-01', False])

    def test_text_validation_unicode_boundaries_nul_and_distinct_rejections(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = 'id,label,note\n1,café,ok\n2,🙂🙂🙂🙂,ok\n3,🙂🙂🙂🙂🙂,ok\n4,abc  ,ok\n5,a\x00b,ok\n6,long\x00,\x00\n'.encode('utf-8')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'label', 'note'],
                      'columns': [{'index': 0, 'name': 'id', 'type': 'bigint'}, {'index': 1, 'name': 'label', 'type': 'character varying(4)'}, {'index': 2, 'name': 'note', 'type': 'text'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['invalidRows'], 4)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 4)
            self.assertEqual([row['logicalNumber'] for row in actual['errors']], [3, 4, 5, 6])
            self.assertEqual([reason['reason'] for reason in actual['errors'][3]['reasons']], ['text_nul', 'text_too_long', 'text_nul'])
            self.assertEqual([item['logicalNumber'] for item in actual['candidates']], [1, 2])
            self.assertNotIn('🙂', json.dumps(actual['errors'], ensure_ascii=False))

    def test_primary_key_duplicates_use_numeric_equality_across_full_file(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = b'id,amount\n1,7\n' + b'9,4\n' * 20 + b'+01,bad\n,5\n-0,1\n0,2\n'
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'amount'],
                      'columns': [{'index': 0, 'name': 'client_id', 'type': 'bigint'}, {'index': 1, 'name': 'amount', 'type': 'integer'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['keyCheck']['duplicateGroups'], 3)
            self.assertEqual(actual['keyCheck']['duplicateRows'], 24)
            self.assertEqual(actual['keyCheck']['sourceRejectedRows'], 25)
            self.assertEqual(actual['keyCheck']['invalidKeyRows'], 1)
            self.assertEqual(actual['keyCheck']['groups'][0]['logicalNumbers'], [1, 22])
            self.assertEqual(actual['keyCheck']['groups'][2]['logicalNumbers'], [24, 25])
            self.assertEqual(actual['invalidRows'], 2)
            self.assertEqual(actual['candidates'], [])

    def test_comparison_candidates_exclude_invalid_and_duplicate_keys(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = b'id,name,amount\n1,Alice,3\n2,Bob,5\n02,Bobby,6\n3,Invalid,bad\n4,Charlie,-2\n'
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'name', 'amount'],
                      'columns': [{'index': 0, 'name': 'client_id', 'type': 'bigint'}, {'index': 1, 'name': 'name', 'type': 'text'}, {'index': 2, 'name': 'amount', 'type': 'integer'}],
                      'keyStatus': 'checked', 'keyIndex': 0, 'compareTarget': True}
            result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual['candidates'], [{'logicalNumber': 1, 'key': 1, 'values': [1, 'Alice', 3]}, {'logicalNumber': 5, 'key': 4, 'values': [4, 'Charlie', -2]}])

    def test_value_check_integer_bounds_and_captured_source(self):
        script = ROOT / 'scripts' / 'functional' / 'csv_value_check.py'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.csv'
            data = (b'id,name\n' + b'1,Alice\n' * 21 + b'-9223372036854775808,ok\n'
                    + b'9223372036854775808,large\n 1,space\n,empty\n')
            path.write_bytes(data)
            config = {'sha256': hashlib.sha256(data).hexdigest(), 'delimiter': ',', 'headers': ['id', 'name'],
                      'columns': [{'index': 0, 'name': 'client_id', 'type': 'bigint'}, {'index': 1, 'name': 'name', 'type': 'text'}]}
            def run():
                result = subprocess.run([sys.executable, str(script), str(path)], input=json.dumps(config).encode(), capture_output=True, check=True)
                return json.loads(result.stdout)
            actual = run()
            self.assertEqual(actual['recordCount'], 25)
            self.assertEqual(actual['invalidRows'], 3)
            self.assertEqual([row['logicalNumber'] for row in actual['errors']], [23, 24, 25])
            self.assertEqual([row['reasons'][0]['reason'] for row in actual['errors']], ['integer_range', 'integer_format', 'integer_format'])
            self.assertNotIn('Alice', json.dumps(actual))
            path.write_bytes(data.replace(b'Alice', b'ALICE'))
            self.assertEqual(run()['error'], 'source_integrity_failed')

    def test_profile_counts_all_records_and_preserves_whitespace(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "source.csv"
            path.write_bytes(b'a,b\n' + b'1, \n' * 20 + b',value\n')
            result = subprocess.run([sys.executable, str(INSPECTOR), str(path), ","], capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual["profile"], [{"emptyCount": 1, "filledCount": 20}, {"emptyCount": 0, "filledCount": 21}])
            path.write_bytes(b'a,b\n')
            result = subprocess.run([sys.executable, str(INSPECTOR), str(path), ","], capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout)["profile"], [{"emptyCount": 0, "filledCount": 0}] * 2)

    def test_existing_reference_fixtures(self):
        spec = importlib.util.spec_from_file_location("spike03_fixtures", FIXTURES)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        files = module.fixtures()
        manifest = json.loads(files["manifest.json"])
        with tempfile.TemporaryDirectory() as temp:
            for case in manifest["cases"]:
                with self.subTest(case=case["id"]):
                    path = Path(temp) / case["file"]
                    path.write_bytes(files[case["file"]])
                    result = subprocess.run([sys.executable, str(INSPECTOR), str(path), case["delimiter"]], capture_output=True, check=True)
                    actual = json.loads(result.stdout)
                    expected = case["expected"]
                    self.assertEqual(actual["ok"], expected["status"] == "accept")
                    if not actual["ok"]:
                        self.assertEqual(actual["error"], expected["reason"])
                        continue
                    if "headers" in expected:
                        self.assertEqual(actual["headers"], expected["headers"])
                    if "records" in expected:
                        self.assertEqual(actual["preview"], [{"logicalNumber": r["logical_number"], "values": r["values"]} for r in expected["records"][:20]])
                    if "logical_record_count" in expected:
                        self.assertEqual(actual["recordCount"], expected["logical_record_count"])
                    if "logical_value_utf8_bytes" in expected:
                        value = actual["headers"][0] if expected["location"] == "header" else actual["preview"][0]["values"][0]
                        self.assertEqual(hashlib.sha256(value.encode("utf-8")).hexdigest(), expected["logical_value_sha256"])

    def test_preview_is_bounded_and_full_file_is_validated(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "source.csv"
            path.write_bytes(b"id\n" + b"1\n" * 25)
            result = subprocess.run([sys.executable, str(INSPECTOR), str(path), ","], capture_output=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual["recordCount"], 25)
            self.assertEqual(len(actual["preview"]), 20)
            path.write_bytes(b"id\n" + b"1\n" * 25 + b"bad,width\n")
            result = subprocess.run([sys.executable, str(INSPECTOR), str(path), ","], capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), {"ok": False, "error": "invalid_width"})
            path.write_bytes(b"id\n" + b"1\n" * 100_001)
            result = subprocess.run([sys.executable, str(INSPECTOR), str(path), ","], capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), {"ok": False, "error": "too_many_records"})


class LocalImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        environment = os.environ.copy()
        environment["CsvImport__StoragePath"] = cls.temp.name
        environment["CsvImport__Python"] = sys.executable
        environment.pop("CsvImport__Inspector", None)
        environment.pop("LocalTarget__ConnectionString", None)
        cls.process = subprocess.Popen(["dotnet", "run", "--no-build", "--project", str(API), "--urls", cls.base], cwd=cls.temp.name, env=environment,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            if cls.process.poll() is not None:
                cls.tearDownClass()
                raise RuntimeError("API did not start")
            try:
                with urllib.request.urlopen(cls.base + "/health/live", timeout=1):
                    break
            except (OSError, urllib.error.URLError):
                time.sleep(0.1)
        else:
            cls.tearDownClass()
            raise RuntimeError("API startup timed out")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "process") and cls.process.poll() is None:
            cls.process.terminate()
            try:
                cls.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.process.kill()
                cls.process.wait()
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        request = urllib.request.Request(self.base + path, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def upload(self, content, delimiter=","):
        boundary = "synapsia-test-boundary"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"delimiter\"\r\n\r\n{delimiter}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"synthetic.csv\"\r\n"
                "Content-Type: text/csv\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        return self.request("POST", "/api/local/sources", body, {"Content-Type": "multipart/form-data; boundary=" + boundary})

    def test_import_lookup_integrity_and_rejection(self):
        status, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Préparer une migration".encode(), page)
        source = b'id,note\r\n1,"hello\r\nworld"\r\n2,fin\r\n'
        status, body = self.upload(source)
        self.assertEqual(status, 201, body)
        info = json.loads(body)
        self.assertEqual(info["sha256"], hashlib.sha256(source).hexdigest())
        self.assertEqual(info["sizeBytes"], len(source))
        self.assertEqual(info["inspection"]["headers"], ["id", "note"])
        self.assertEqual(info["inspection"]["recordCount"], 2)
        self.assertEqual(info["inspection"]["profile"], [{"emptyCount": 0, "filledCount": 2}] * 2)
        self.assertEqual(info["inspection"]["preview"][0], {"logicalNumber": 1, "values": ["1", "hello\r\nworld"]})
        status, body = self.request("GET", "/api/local/sources/" + info["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), info)
        status, body = self.upload(source)
        self.assertEqual(status, 201, body)
        self.assertNotEqual(json.loads(body)["id"], info["id"])
        before = set(Path(self.temp.name).iterdir())
        status, body = self.upload(b"id,id\n1,2\n")
        self.assertEqual(status, 422, body)
        self.assertEqual(json.loads(body)["error"], "invalid_header")
        self.assertEqual(set(Path(self.temp.name).iterdir()), before)
        stored = Path(self.temp.name) / info["id"].replace("-", "") / "source.csv"
        stored.write_bytes(source.replace(b"hello", b"HELLO"))
        status, body = self.request("GET", "/api/local/sources/" + info["id"])
        self.assertEqual(status, 409, body)
        self.assertEqual(json.loads(body)["error"], "source_integrity_failed")
        status, _ = self.request("GET", "/", headers={"Origin": "https://example.com"})
        self.assertEqual(status, 403)

    def test_stylesheet_is_served_locally_and_rejects_foreign_origin(self):
        status, page = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'href="/synapsia.css"', page)
        with urllib.request.urlopen(self.base + '/synapsia.css', timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), 'text/css')
            self.assertEqual(response.read(), (API.parent / 'wwwroot' / 'synapsia.css').read_bytes())
        status, _ = self.request('GET', '/synapsia.css', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_report_script_is_served_locally_and_rejects_foreign_origin(self):
        status, page = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'<script src="/report-utils.js"></script>', page)
        self.assertLess(page.index(b'<script src="/report-utils.js"></script>'), page.index(b'  <script>'))
        with urllib.request.urlopen(self.base + '/report-utils.js', timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), 'text/javascript')
            self.assertEqual(response.read(), (API.parent / 'wwwroot' / 'report-utils.js').read_bytes())
        status, _ = self.request('GET', '/report-utils.js', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_mapping_script_is_served_locally_and_rejects_foreign_origin(self):
        status, page = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'<script src="/mapping-utils.js"></script>', page)
        self.assertLess(page.index(b'<script src="/mapping-utils.js"></script>'), page.index(b'  <script>'))
        with urllib.request.urlopen(self.base + '/mapping-utils.js', timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), 'text/javascript')
            self.assertEqual(response.read(), (API.parent / 'wwwroot' / 'mapping-utils.js').read_bytes())
        status, _ = self.request('GET', '/mapping-utils.js', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_api_script_is_served_locally_and_rejects_foreign_origin(self):
        status, page = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'<script src="/local-api.js"></script>', page)
        self.assertLess(page.index(b'<script src="/local-api.js"></script>'), page.index(b'  <script>'))
        with urllib.request.urlopen(self.base + '/local-api.js', timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), 'text/javascript')
            self.assertEqual(response.read(), (API.parent / 'wwwroot' / 'local-api.js').read_bytes())
        status, _ = self.request('GET', '/local-api.js', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_target_discovery_requires_configuration_and_local_origin(self):
        status, body = self.request("GET", "/api/local/target/tables")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "target_not_configured")
        status, _ = self.request("GET", "/api/local/target/tables", headers={"Origin": "https://example.com"})
        self.assertEqual(status, 403)

    def test_report_observations_integrity_and_legacy_report(self):
        report_id = 'aaaaaaaa-bbbb-cccc-dddd-ffffffffffff'
        directory = Path(self.temp.name) / 'reports' / report_id.replace('-', '')
        directory.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, directory)
        report_path = directory / 'report.json'; observation_path = directory / 'observations.json'
        url = '/api/local/reports/' + report_id + '/observations'
        report_path.write_text(json.dumps({'id': report_id}), encoding='utf-8')
        status, _ = self.request('GET', url)
        self.assertEqual(status, 404)
        data = b'["absent","source_rejected"]'
        observation_path.write_bytes(data)
        report = {'id': report_id, 'source': {'recordCount': 2}, 'observations': {'version': 1, 'count': 2, 'sha256': hashlib.sha256(data).hexdigest()}}
        report_path.write_text(json.dumps(report), encoding='utf-8')
        status, body = self.request('GET', url)
        self.assertEqual((status, body), (200, data))
        status, _ = self.request('GET', url, headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)
        observation_path.write_bytes(b'[]')
        status, _ = self.request('GET', url)
        self.assertEqual(status, 409)

    def test_rejection_details_integrity_and_legacy_report(self):
        report_id = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        directory = Path(self.temp.name) / 'reports' / report_id.replace('-', '')
        directory.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, directory)
        report_path = directory / 'report.json'
        detail_path = directory / 'rejections.json'
        path = '/api/local/reports/' + report_id + '/rejections'
        report_path.write_text(json.dumps({'id': report_id}), encoding='utf-8')
        status, _ = self.request('GET', path)
        self.assertEqual(status, 404)
        details = b'[{"logicalNumber":1,"code":"duplicate_key","source":null,"target":null}]'
        detail_path.write_bytes(details)
        report_path.write_text(json.dumps({'id': report_id, 'rejectionDetails': {'version': 1, 'sha256': hashlib.sha256(details).hexdigest()}}), encoding='utf-8')
        status, body = self.request('GET', path)
        self.assertEqual((status, body), (200, details))
        status, _ = self.request('GET', path, headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)
        detail_path.write_bytes(b'[]')
        status, body = self.request('GET', path)
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)['error'], 'rejection_details_unavailable')

    def test_unknown_report_and_cross_origin(self):
        path = '/api/local/reports/11111111-1111-1111-1111-111111111111'
        status, body = self.request('GET', path)
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)['error'], 'report_not_found')
        status, _ = self.request('GET', path, headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_report_listing_order_incomplete_and_local_origin(self):
        reports = Path(self.temp.name) / 'reports'
        reports.mkdir(exist_ok=True)
        ids = ['aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb']
        for index, report_id in enumerate(ids):
            directory = reports / report_id.replace('-', '')
            directory.mkdir()
            report = {'id': report_id, 'generatedAtUtc': f'2026-01-0{index + 1}T12:00:00Z', 'status': 'partial',
                      'source': {'id': '11111111-1111-1111-1111-111111111111'}, 'target': {'schema': 'public', 'table': 'clients'},
                      'findings': {'blocking': []}, 'rejectionThreshold': {'limit': 1, 'detectedDistinct': 0}, 'privateValue': 'not-for-list'}
            (directory / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        broken = reports / 'cccccccccccccccccccccccccccccccc'
        broken.mkdir()
        (broken / 'report.json').write_text('{', encoding='utf-8')
        (reports / 'dddddddddddddddddddddddddddddddd.pending').mkdir()
        status, body = self.request('GET', '/api/local/reports')
        self.assertEqual(status, 200)
        listing = json.loads(body)
        self.assertEqual([item['id'] for item in listing['reports']], list(reversed(ids)))
        self.assertEqual(listing['unreadable'], 1)
        self.assertFalse(listing['truncated'])
        self.assertNotIn(b'not-for-list', body)
        status, body = self.request('POST', '/api/local/reports/' + ids[0] + '/check-target')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['status'], 'not_available')
        status, _ = self.request('POST', '/api/local/reports/' + ids[0] + '/check-target', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_joint_preconditions_recheck_source_and_legacy_signature(self):
        source_id = 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee'
        report_id = 'ffffffff-ffff-ffff-ffff-ffffffffffff'
        source_dir = Path(self.temp.name) / source_id.replace('-', '')
        source_dir.mkdir()
        self.addCleanup(shutil.rmtree, source_dir)
        content = b'id\n1\n'
        digest = hashlib.sha256(content).hexdigest()
        source_path = source_dir / 'source.csv'
        source_path.write_bytes(content)
        (source_dir / 'metadata.json').write_text(json.dumps({'id': source_id, 'sha256': digest, 'sizeBytes': len(content), 'delimiter': ',', 'inspection': {'recordCount': 1}}), encoding='utf-8')
        report_dir = Path(self.temp.name) / 'reports' / report_id.replace('-', '')
        report_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, report_dir)
        report = {'id': report_id, 'source': {'id': source_id, 'sha256': digest, 'delimiter': ',', 'recordCount': 1}}
        (report_dir / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        path = '/api/local/reports/' + report_id + '/check-preconditions'
        status, body = self.request('POST', path)
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual((result['source'], result['target'], result['overall']), ('intact', 'not_available', 'new_report_required'))
        self.assertEqual((result['engine'], result['runtime']), ('not_available', 'not_available'))
        self.assertEqual(result['privileges'], 'not_available')
        self.assertEqual(result['rejections'], 'not_available')
        detail_path = report_dir / 'rejections.json'
        detail_bytes = b'[]'
        detail_path.write_bytes(detail_bytes)
        report['rejectionDetails'] = {'version': 1, 'sha256': hashlib.sha256(detail_bytes).hexdigest()}
        (report_dir / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        status, body = self.request('POST', path)
        self.assertEqual(json.loads(body)['rejections'], 'intact')
        detail_path.write_bytes(b'[1]')
        status, body = self.request('POST', path)
        self.assertEqual(json.loads(body)['rejections'], 'changed')
        detail_path.unlink()
        status, body = self.request('POST', path)
        self.assertEqual(json.loads(body)['rejections'], 'missing')
        report['rejectionDetails']['version'] = 2
        (report_dir / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        status, body = self.request('POST', path)
        self.assertEqual(json.loads(body)['rejections'], 'unsupported_version')
        source_path.write_bytes(b'id\n2\n')
        status, body = self.request('POST', path)
        self.assertEqual(json.loads(body)['source'], 'changed')
        source_path.unlink()
        status, body = self.request('POST', path)
        self.assertEqual(json.loads(body)['source'], 'missing')
        status, _ = self.request('POST', path, headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)

    def test_revision_listing_and_local_origin(self):
        revision_id = '99999999-9999-9999-9999-999999999999'
        revision_dir = Path(self.temp.name) / 'revisions' / revision_id.replace('-', '')
        revision_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, revision_dir)
        revision = {'id': revision_id, 'version': 1, 'createdAtUtc': '2026-01-01T12:00:00+00:00', 'status': 'draft',
                    'source': {'id': '11111111-1111-1111-1111-111111111111', 'sha256': 'a' * 64, 'delimiter': ',', 'recordCount': 2},
                    'target': {'schema': 'public', 'table': 'clients', 'connectionIdentity': 'b' * 64},
                    'configuration': {'columns': ['id'], 'rejectThreshold': 0}}
        (revision_dir / 'revision.json').write_text(json.dumps(revision), encoding='utf-8')
        status, body = self.request('GET', '/api/local/revisions/' + revision_id)
        self.assertEqual(status, 200)
        revision['configuration']['conversions'] = None
        revision['configuration']['transforms'] = None
        revision['configuration']['key'] = None
        revision['runtime'] = None
        revision['engine'] = None
        self.assertEqual(json.loads(body), revision)
        status, body = self.request('GET', '/api/local/revisions')
        self.assertEqual(status, 200)
        self.assertIn(revision_id, [item['id'] for item in json.loads(body)['revisions']])
        status, _ = self.request('GET', '/api/local/revisions', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)
        status, _ = self.request('GET', '/api/local/reports', headers={'Origin': 'https://example.com'})
        self.assertEqual(status, 403)


class RevisionCreationTests(unittest.TestCase):
    request = LocalImportTests.request
    upload = LocalImportTests.upload

    def test_create_revision_and_refuse_changed_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                self.base = f'http://127.0.0.1:{sock.getsockname()[1]}'
            environment = os.environ.copy()
            environment['CsvImport__StoragePath'] = temp
            environment['CsvImport__Python'] = sys.executable
            environment.pop('CsvImport__Inspector', None)
            environment['LocalTarget__ConnectionString'] = 'Host=127.0.0.1;Port=55432;Database=synthetic;Username=writer;Password=synthetic_password'
            process = subprocess.Popen(['dotnet', 'run', '--no-build', '--project', str(API), '--urls', self.base], cwd=temp, env=environment,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(150):
                    if process.poll() is not None:
                        self.fail('API did not start')
                    try:
                        with urllib.request.urlopen(self.base + '/health/live', timeout=1):
                            break
                    except (OSError, urllib.error.URLError):
                        time.sleep(.1)
                else:
                    self.fail('API startup timed out')
                status, body = self.upload(b'id,name\n1,Alice\n')
                self.assertEqual(status, 201)
                source = json.loads(body)
                revision_body = {'sourceId': source['id'], 'sourceSha256': source['sha256'], 'schema': 'public', 'table': 'clients', 'columns': ['id', 'name'], 'rejectThreshold': 0,
                                 'key': {'name': 'clients_pkey', 'kind': 'primary', 'columns': ['id']}}
                headers = {'Content-Type': 'application/json'}
                status, body = self.request('POST', '/api/local/revisions', json.dumps(revision_body).encode(), headers)
                self.assertEqual(status, 201, body)
                revision = json.loads(body)
                self.assertEqual(revision['status'], 'draft')
                self.assertEqual(revision['configuration']['key'], revision_body['key'])
                self.assertTrue(all(revision['runtime'].get(key) for key in ('implementation', 'python', 'unicode')))
                self.assertNotIn(b'synthetic_password', body)
                status, body = self.request('GET', '/api/local/revisions/' + revision['id'])
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), revision)
                revision_file = Path(temp) / 'revisions' / revision['id'].replace('-', '') / 'revision.json'
                legacy_revision = dict(revision)
                legacy_revision['runtime'] = None
                revision_file.write_text(json.dumps(legacy_revision), encoding='utf-8')
                same = {'sourceId': source['id'], 'schema': 'public', 'table': 'clients', 'columns': ['id', 'name'], 'rejectThreshold': 0, 'createReport': True, 'revisionId': revision['id'], 'key': revision_body['key']}
                status, body = self.request('POST', '/api/local/target/check-values', json.dumps(same).encode(), headers)
                self.assertEqual((status, json.loads(body)['error']), (409, 'revision_runtime_missing'))
                revision_file.write_text(json.dumps(revision), encoding='utf-8')
                altered_key = {**same, 'key': {'name': 'other_key', 'kind': 'unique', 'columns': ['id']}}
                status, body = self.request('POST', '/api/local/target/check-values', json.dumps(altered_key).encode(), headers)
                self.assertEqual((status, json.loads(body)['error']), (409, 'revision_mismatch'))
                legacy_revision = dict(revision)
                legacy_revision['configuration'] = {**revision['configuration'], 'key': None}
                revision_file.write_text(json.dumps(legacy_revision), encoding='utf-8')
                status, body = self.request('POST', '/api/local/target/check-values', json.dumps(same).encode(), headers)
                self.assertEqual((status, json.loads(body)['error']), (409, 'revision_key_missing'))
                revision_file.write_text(json.dumps(revision), encoding='utf-8')
                invalid_revision = {**revision_body, 'key': None}
                status, body = self.request('POST', '/api/local/revisions', json.dumps(invalid_revision).encode(), headers)
                self.assertEqual((status, json.loads(body)['error']), (400, 'invalid_revision_key'))
                changed = {'sourceId': source['id'], 'schema': 'public', 'table': 'clients', 'columns': ['id', ''], 'rejectThreshold': 0, 'createReport': True, 'revisionId': revision['id'], 'key': revision_body['key']}
                status, body = self.request('POST', '/api/local/target/check-values', json.dumps(changed).encode(), headers)
                self.assertEqual(status, 409, body)
                self.assertEqual(json.loads(body)['error'], 'revision_mismatch')
                revision_body['conversions'] = ['none', 'date_yyyy_mm_dd']
                status, body = self.request('POST', '/api/local/revisions', json.dumps(revision_body).encode(), headers)
                self.assertEqual(status, 201, body)
                converted_revision = json.loads(body)
                changed = {'sourceId': source['id'], 'schema': 'public', 'table': 'clients', 'columns': ['id', 'name'], 'rejectThreshold': 0, 'createReport': True, 'revisionId': converted_revision['id'], 'conversions': ['none', 'none'], 'key': revision_body['key']}
                status, body = self.request('POST', '/api/local/target/check-values', json.dumps(changed).encode(), headers)
                self.assertEqual(status, 409, body)
                self.assertEqual(json.loads(body)['error'], 'revision_mismatch')
                revision_body['conversions'] = ['none', 'unknown']
                status, _ = self.request('POST', '/api/local/revisions', json.dumps(revision_body).encode(), headers)
                self.assertEqual(status, 400)
                revision_body['conversions'] = ['none', 'date_yyyy_mm_dd']
                revision_body['transforms'] = ['trim', 'none']
                status, body = self.request('POST', '/api/local/revisions', json.dumps(revision_body).encode(), headers)
                self.assertEqual(status, 201, body)
                trimmed_revision = json.loads(body)
                changed = {'sourceId': source['id'], 'schema': 'public', 'table': 'clients', 'columns': ['id', 'name'], 'rejectThreshold': 0, 'createReport': True, 'revisionId': trimmed_revision['id'], 'conversions': ['none', 'date_yyyy_mm_dd'], 'transforms': ['none', 'none'], 'key': revision_body['key']}
                status, body = self.request('POST', '/api/local/target/check-values', json.dumps(changed).encode(), headers)
                self.assertEqual(status, 409, body)
                self.assertEqual(json.loads(body)['error'], 'revision_mismatch')
                revision_body['transforms'] = ['unknown', 'none']
                status, _ = self.request('POST', '/api/local/revisions', json.dumps(revision_body).encode(), headers)
                self.assertEqual(status, 400)
                revision_body['transforms'] = ['trim', 'none']
                path = Path(temp) / source['id'].replace('-', '') / 'source.csv'
                path.write_bytes(b'id,name\n1,ALICE\n')
                status, body = self.request('POST', '/api/local/revisions', json.dumps(revision_body).encode(), headers)
                self.assertEqual(status, 409, body)
                self.assertEqual(json.loads(body)['error'], 'source_integrity_failed')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


if __name__ == "__main__":
    unittest.main()
