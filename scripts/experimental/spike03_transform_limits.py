#!/usr/bin/env python3
"""Bounded experimental string transformations and independent boundary cases."""

import sys

MAX_OPS = 10
MAX_PARAMETER = 16_384
MAX_VALUE = 65_536


class Rejected(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def size(value):
    return len(value.encode("utf-8"))


def prepare(operations):
    if len(operations) > MAX_OPS:
        raise Rejected("configuration")
    for operation in operations:
        if not isinstance(operation, tuple) or not operation:
            raise Rejected("configuration")
        kind = operation[0]
        if kind == "append" and len(operation) == 2:
            parameters = operation[1:]
        elif kind == "replace" and len(operation) == 3:
            parameters = operation[1:]
        else:
            raise Rejected("configuration")
        if any(not isinstance(p, str) or size(p) > MAX_PARAMETER for p in parameters):
            raise Rejected("configuration")
        # Empty search is omitted from this prototype, not forbidden by ENF-017.
        if kind == "replace" and not operation[1]:
            raise Rejected("unsupported")
    return tuple(operations)


def apply(value, operations):
    for operation in operations:
        if operation[0] == "append":
            addition = operation[1]
            if size(value) + size(addition) > MAX_VALUE:
                raise Rejected("value_too_large")
            value = value + addition
        else:
            old, new = operation[1:]
            count = value.count(old)
            output_bytes = size(value) + count * (size(new) - size(old))
            if output_bytes > MAX_VALUE:
                raise Rejected("value_too_large")
            value = value.replace(old, new)
    return value


def run_case(initial, operations):
    try:
        result = apply(initial, prepare(operations))
    except Rejected as exc:
        return ("rejected", exc.reason)
    return ("ok", size(result))


def main():
    # Expected outcomes are manually specified, independently of the candidate.
    cases = [
        ("ten_operations", "a", [("append", "")] * 10, ("ok", 1)),
        ("eleven_operations", "a", [("append", "")] * 11, ("rejected", "configuration")),
        ("parameter_ascii_boundary", "", [("append", "x" * 16384)], ("ok", 16384)),
        ("parameter_ascii_over", "", [("append", "x" * 16385)], ("rejected", "configuration")),
        ("parameter_unicode_boundary", "", [("append", "é" * 8192)], ("ok", 16384)),
        ("parameter_unicode_over", "", [("append", "é" * 8192 + "x")], ("rejected", "configuration")),
        ("output_ascii_boundary", "x" * 49152, [("append", "x" * 16384)], ("ok", 65536)),
        ("output_ascii_over", "x" * 49153, [("append", "x" * 16384)], ("rejected", "value_too_large")),
        ("output_unicode_boundary", "é" * 24576, [("append", "é" * 8192)], ("ok", 65536)),
        ("output_unicode_over", "é" * 24576 + "x", [("append", "é" * 8192)], ("rejected", "value_too_large")),
        ("replace_boundary", "x" * 4096, [("replace", "x", "y" * 16)], ("ok", 65536)),
        ("replace_over", "x" * 4097, [("replace", "x", "y" * 16)], ("rejected", "value_too_large")),
        ("successive_expansion", "x" * 4096, [("replace", "x", "xx"), ("replace", "x", "x" * 8)], ("ok", 65536)),
        ("intermediate_before_shrink", "x" * 4097, [("replace", "x", "x" * 16), ("replace", "x", "")], ("rejected", "value_too_large")),
        ("oversized_key", "x" * 4097, [("replace", "x", "x" * 16)], ("rejected", "value_too_large")),
        ("invalid_operation", "a", [("unknown", "x")], ("rejected", "configuration")),
        ("invalid_parameter_type", "a", [("append", 42)], ("rejected", "configuration")),
        ("empty_search_unsupported", "a", [("replace", "", "x")], ("rejected", "unsupported")),
    ]
    failures = 0
    for name, initial, operations, expected in cases:
        actual = run_case(initial, operations)
        if actual == expected:
            print(f"OK {name}")
        else:
            failures += 1
            print(f"ÉCHEC {name} : attendu {expected!r}, obtenu {actual!r}", file=sys.stderr)
    print(f"{len(cases) - failures}/{len(cases)} cas conformes aux attentes expérimentales")
    print("Prototype limité ; SPIKE-03 reste non qualifié.")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
