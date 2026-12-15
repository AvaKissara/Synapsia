#!/usr/bin/env python3
"""Bounded local value check of a captured CSV; no target database writes."""
import csv
import hashlib
import io
import json
import re
import sys
from pathlib import Path

from csv_inspect import MAX_BYTES, MAX_FIELD_BYTES, MAX_RECORDS, check_values, checked_lines


def check(path, config):
    with path.open('rb') as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != config['sha256']:
        return {'ok': False, 'error': 'source_integrity_failed'}
    csv.field_size_limit(MAX_FIELD_BYTES + 1)
    text = io.TextIOWrapper(io.BytesIO(data), encoding='utf-8-sig', newline='')
    reader = csv.reader(checked_lines(text), delimiter=config['delimiter'], quotechar='"', doublequote=True, strict=True)
    headers = next(reader, None)
    if headers != config['headers']:
        return {'ok': False, 'error': 'source_integrity_failed'}
    errors = []
    invalid_rows = 0
    count = 0
    for row in reader:
        count += 1
        if count > MAX_RECORDS or len(row) != len(headers):
            return {'ok': False, 'error': 'source_invalid'}
        check_values(row)
        reasons = []
        for column in config['columns']:
            value = row[column['index']]
            if column['type'] not in ('integer', 'bigint'):
                continue
            if not re.fullmatch(r'[+-]?[0-9]+', value, flags=re.ASCII):
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'integer_format'})
                continue
            magnitude = value.lstrip('+-').lstrip('0') or '0'
            if len(magnitude) > 19:
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'integer_range'})
                continue
            number = int(('-' if value.startswith('-') else '') + magnitude)
            limit = 31 if column['type'] == 'integer' else 63
            if number < -(1 << limit) or number >= (1 << limit):
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'integer_range'})
        if reasons:
            invalid_rows += 1
            if len(errors) < 50:
                errors.append({'logicalNumber': count, 'reasons': reasons})
    return {'ok': True, 'recordCount': count, 'invalidRows': invalid_rows, 'errors': errors}


def main():
    try:
        config = json.load(sys.stdin)
        result = check(Path(sys.argv[1]), config)
    except Exception:
        result = {'ok': False, 'error': 'source_invalid'}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
