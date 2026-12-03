#!/usr/bin/env python3
"""Experimental exact integer/decimal parsing and composite-key analysis."""

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext

from spike03_csv_candidate import valid_iso_date


class ValueRejected(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def parse_integer(value):
    if not re.fullmatch(r"[+-]?[0-9]+", value, flags=re.ASCII):
        raise ValueRejected("invalid_format")
    number = int(value)
    if not -(2**63) <= number <= 2**63 - 1:
        raise ValueRejected("out_of_range")
    return number


def parse_decimal(value, separator, precision, scale):
    if separator not in (".", ",") or not (0 <= scale <= precision):
        raise ValueError("unsupported decimal configuration")
    pattern = r"[+-]?[0-9]+(?:" + re.escape(separator) + r"[0-9]+)?"
    if not re.fullmatch(pattern, value, flags=re.ASCII):
        raise ValueRejected("invalid_format")
    try:
        with localcontext() as context:
            context.prec = max(precision + 2, len(value) + scale + 3)
            number = Decimal(value.replace(separator, "."))
            quantum = Decimal(1).scaleb(-scale)
            quantized = number.quantize(quantum)
            if number != quantized:
                raise ValueRejected("inexact_scale")
            if abs(quantized) >= Decimal(10) ** (precision - scale):
                raise ValueRejected("out_of_range")
            return quantized
    except InvalidOperation as exc:
        raise ValueRejected("out_of_range") from exc


def analyze_composite(records):
    groups = defaultdict(list)
    transformed_keys = {}
    invalid_keys = []
    invalid_dates = []
    for record in records:
        number = record["logical_number"]
        region, code, date = record["values"]
        region = region.strip()
        try:
            if not region:
                raise ValueRejected("invalid_key")
            parsed = parse_integer(code)
        except ValueRejected:
            invalid_keys.append(number)
        else:
            key = (region, str(parsed))
            transformed_keys[number] = list(key)
            groups[key].append(number)
        if not valid_iso_date(date):
            invalid_dates.append(number)
    duplicates = [{"transformed_key": list(key), "logical_numbers": numbers}
                  for key, numbers in sorted(groups.items()) if len(numbers) > 1]
    duplicate_lines = {number for group in duplicates for number in group["logical_numbers"]}
    return {"duplicate_groups": duplicates, "invalid_key_logical_numbers": invalid_keys,
            "invalid_date_logical_numbers": invalid_dates,
            "unique_rejected_logical_numbers": sorted(duplicate_lines | set(invalid_keys) | set(invalid_dates)),
            "transformed_keys": transformed_keys}
