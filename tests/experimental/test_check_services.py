"""Protocol checks do not require Docker or running services."""

import importlib.util
from pathlib import Path
import socket
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "experimental" / "check_services.py"
SPEC = importlib.util.spec_from_file_location("check_services", SCRIPT)
check_services = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_services)


class FakeConnection:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.sent = b""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def sendall(self, value):
        self.sent += value

    def recv(self, size):
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        if len(chunk) > size:
            self.chunks.insert(0, chunk[size:])
        return chunk[:size]


class ServiceProtocolTests(unittest.TestCase):
    def test_postgres_ssl_response_is_required(self):
        connection = FakeConnection([b"S"])
        with patch.object(socket, "create_connection", return_value=connection):
            check_services.check_postgres("postgres-target")
        self.assertEqual(connection.sent, b"\x00\x00\x00\x08\x04\xd2\x16\x2f")

    def test_postgres_rejects_non_protocol_response(self):
        with patch.object(socket, "create_connection", return_value=FakeConnection([b"X"])):
            with self.assertRaises(RuntimeError):
                check_services.check_postgres("postgres-target")

    def test_rabbit_accepts_fragmented_connection_start(self):
        connection = FakeConnection([b"\x01\x00", b"\x00\x00\x00\x00\x04", b"\x00\x0a", b"\x00\x0a"])
        with patch.object(socket, "create_connection", return_value=connection):
            check_services.check_rabbitmq("rabbitmq")
        self.assertEqual(connection.sent, b"AMQP\x00\x00\x09\x01")

    def test_rabbit_rejects_other_method(self):
        connection = FakeConnection([b"\x01\x00\x00\x00\x00\x00\x04", b"\x00\x0a\x00\x0b"])
        with patch.object(socket, "create_connection", return_value=connection):
            with self.assertRaises(RuntimeError):
                check_services.check_rabbitmq("rabbitmq")

    def test_rabbit_rejects_truncated_header(self):
        connection = FakeConnection([b"\x01\x00"])
        with patch.object(socket, "create_connection", return_value=connection):
            with self.assertRaises(RuntimeError):
                check_services.check_rabbitmq("rabbitmq")


if __name__ == "__main__":
    unittest.main()
