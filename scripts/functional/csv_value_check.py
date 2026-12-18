#!/usr/bin/env python3
"""Bounded local value check of a captured CSV; no target database writes."""
import csv
import datetime
import hashlib
import io
import json
import re
import sys
import unicodedata
from pathlib import Path

import csv_inspect
import spike03_csv_candidate
import spike03_numeric_candidate
from csv_inspect import MAX_BYTES, MAX_FIELD_BYTES, MAX_RECORDS, check_values, checked_lines
from spike03_numeric_candidate import ValueRejected, parse_decimal


def engine_identity():
    paths = {'valueCheck': __file__, 'csvInspect': csv_inspect.__file__,
             'csvCandidate': spike03_csv_candidate.__file__, 'numericCandidate': spike03_numeric_candidate.__file__}
    return {name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for name, path in paths.items()}


def check(path, config):
    runtime = {'implementation': sys.implementation.name, 'python': '.'.join(map(str, sys.version_info[:3])), 'unicode': unicodedata.unidata_version}
    if config.get('expectedRuntime') is not None and config['expectedRuntime'] != runtime:
        return {'ok': False, 'error': 'revision_runtime_mismatch'}
    if config.get('expectedEngine') is not None and config['expectedEngine'] != engine_identity():
        return {'ok': False, 'error': 'revision_engine_mismatch'}
    if any(column.get('transform', 'none') not in ('none', 'trim', 'empty_to_null', 'trim_empty_to_null', 'lower', 'upper', 'trim_lower', 'trim_upper') for column in config['columns']):
        return {'ok': False, 'error': 'invalid_mapping'}
    if any(column.get('transform') in ('empty_to_null', 'trim_empty_to_null') and column['type'] != 'text' and not column['type'].startswith('character varying(') for column in config['columns']):
        return {'ok': False, 'error': 'invalid_mapping'}
    if any(column.get('transform') in ('lower', 'upper', 'trim_lower', 'trim_upper') and column['type'] != 'text' and not column['type'].startswith('character varying(') for column in config['columns']):
        return {'ok': False, 'error': 'invalid_mapping'}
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
    all_errors = []
    detail_count = 0
    invalid_rows = 0
    invalid_numbers = set()
    count = 0
    key_status = config.get('keyStatus', 'unsupported_primary_key')
    key_indices = config.get('keyIndices', [config.get('keyIndex', -1)])
    key_positions = {index: position for position, index in enumerate(key_indices)}
    keys = {}
    invalid_keys = 0
    candidates = []
    preview = []
    for row in reader:
        count += 1
        if count > MAX_RECORDS or len(row) != len(headers):
            return {'ok': False, 'error': 'source_invalid'}
        check_values(row)
        reasons = []
        key_parts = [None] * len(key_indices)
        converted = []
        for column in config['columns']:
            value = row[column['index']]
            transform = column.get('transform', 'none')
            if transform in ('trim', 'trim_empty_to_null', 'trim_lower', 'trim_upper'):
                value = value.strip()
            if transform in ('lower', 'trim_lower'):
                value = value.lower()
            elif transform in ('upper', 'trim_upper'):
                value = value.upper()
            if len(value.encode('utf-8')) > 65536:
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'transform_too_large'})
                converted.append(None)
                continue
            if transform in ('empty_to_null', 'trim_empty_to_null') and value == '':
                converted.append(None)
                continue
            if column['type'].startswith('numeric('):
                precision, scale = (int(part) for part in column['type'][len('numeric('):-1].split(','))
                separator = '.' if column['conversion'] == 'decimal_dot' else ','
                try:
                    converted.append(format(parse_decimal(value, separator, precision, scale), 'f'))
                except ValueRejected as error:
                    reason = {'invalid_format': 'decimal_format', 'inexact_scale': 'decimal_scale', 'out_of_range': 'decimal_range'}[error.reason]
                    reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': reason})
                    converted.append(None)
                continue
            if column['type'] == 'date':
                try:
                    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value, flags=re.ASCII):
                        raise ValueError('invalid format')
                    datetime.date.fromisoformat(value)
                    converted.append(value)
                except ValueError:
                    reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'date_invalid'})
                    converted.append(None)
                continue
            if column['type'] == 'boolean':
                if value not in ('true', 'false'):
                    reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'boolean_invalid'})
                    converted.append(None)
                else:
                    converted.append(value == 'true')
                continue
            if column['type'] == 'text' or column['type'].startswith('character varying('):
                is_key = key_status == 'checked' and column['index'] in key_positions
                key_valid = True
                if '\x00' in value:
                    reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'text_nul'})
                    key_valid = False
                if column['type'].startswith('character varying('):
                    limit = int(column['type'][len('character varying('):-1])
                    if len(value) > limit:
                        reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'text_too_long'})
                        key_valid = False
                if is_key and value == '':
                    reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'empty_key'})
                    key_valid = False
                if is_key and key_valid:
                    key_parts[key_positions[column['index']]] = value
                converted.append(value)
                continue
            if column['type'] not in ('integer', 'bigint'):
                converted.append(value)
                continue
            if not re.fullmatch(r'[+-]?[0-9]+', value, flags=re.ASCII):
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'integer_format'})
                converted.append(None)
                continue
            magnitude = value.lstrip('+-').lstrip('0') or '0'
            if len(magnitude) > 19:
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'integer_range'})
                converted.append(None)
                continue
            number = int(('-' if value.startswith('-') else '') + magnitude)
            limit = 31 if column['type'] == 'integer' else 63
            if number < -(1 << limit) or number >= (1 << limit):
                reasons.append({'source': headers[column['index']], 'target': column['name'], 'reason': 'integer_range'})
                converted.append(None)
                continue
            converted.append(number)
            if key_status == 'checked' and column['index'] in key_positions:
                key_parts[key_positions[column['index']]] = number
        key_value = None
        if key_status == 'checked' and key_parts and all(part is not None for part in key_parts):
            key_value = key_parts[0] if len(key_parts) == 1 else tuple(key_parts)
        if key_status == 'checked':
            if key_value is None:
                invalid_keys += 1
            else:
                keys.setdefault(key_value, []).append(count)
        if reasons:
            invalid_rows += 1
            invalid_numbers.add(count)
            if config.get('fullDetails'):
                detail_count += len(reasons)
                if detail_count > 100000:
                    return {'ok': False, 'error': 'reject_detail_limit_exceeded'}
                all_errors.append({'logicalNumber': count, 'reasons': reasons})
            if len(errors) < 50:
                errors.append({'logicalNumber': count, 'reasons': reasons})
        elif config.get('compareTarget') and key_status == 'checked':
            candidates.append({'logicalNumber': count, 'key': key_value, 'values': converted})
        if config.get('preview') and len(preview) < 10:
            fields = []
            for position, column in enumerate(config['columns']):
                value = converted[position]
                field_errors = [item['reason'] for item in reasons if item['target'] == column['name']]
                after = None if field_errors or value is None else str(value).lower() if isinstance(value, bool) else str(value)
                fields.append({'source': headers[column['index']], 'target': column['name'],
                               'before': row[column['index']], 'after': after,
                               'errors': field_errors})
            preview.append({'logicalNumber': count, 'fields': fields})
    key_check = {'status': key_status}
    if key_status == 'checked':
        key_types = [next(column['type'] for column in config['columns'] if column['index'] == index) for index in key_indices]
        key_check['type'] = key_types[0] if len(key_types) == 1 else 'composite'
        key_check['types'] = key_types
        duplicates = [numbers for numbers in keys.values() if len(numbers) > 1]
        duplicate_numbers = {number for group in duplicates for number in group}
        key_check.update({'invalidKeyRows': invalid_keys, 'duplicateGroups': len(duplicates),
                          'duplicateRows': sum(len(numbers) for numbers in duplicates),
                          'sourceRejectedRows': len(invalid_numbers | duplicate_numbers),
                          'groups': [{'logicalNumbers': numbers[:50], 'count': len(numbers)} for numbers in duplicates[:50]]})
    result = {'ok': True, 'recordCount': count, 'invalidRows': invalid_rows, 'errors': errors, 'keyCheck': key_check}
    if config.get('preview'):
        result['preview'] = preview
    if config.get('fullDetails'):
        result['allErrors'] = all_errors
        result['duplicateNumbers'] = sorted(duplicate_numbers) if key_status == 'checked' else []
    if config.get('compareTarget') and key_status == 'checked':
        result['candidates'] = [item for item in candidates if item['key'] is not None and len(keys[item['key']]) == 1]
    return result


def main():
    if len(sys.argv) == 2 and sys.argv[1] == '--identity':
        sys.stdout.buffer.write(json.dumps(engine_identity()).encode('utf-8'))
        return
    try:
        config = json.load(sys.stdin)
        result = check(Path(sys.argv[1]), config)
    except Exception:
        result = {'ok': False, 'error': 'source_invalid'}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))


if __name__ == '__main__':
    main()
