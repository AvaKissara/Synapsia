"""Check network and protocol reachability from the experimental tools container."""

import socket
import struct
import sys


def check_postgres(host: str) -> None:
    with socket.create_connection((host, 5432), timeout=5) as connection:
        # PostgreSQL SSLRequest elicits S or N without sending credentials.
        connection.sendall(struct.pack("!II", 8, 80877103))
        if connection.recv(1) not in (b"S", b"N"):
            raise RuntimeError("unexpected PostgreSQL protocol response")


def check_rabbitmq(host: str) -> None:
    with socket.create_connection((host, 5672), timeout=5) as connection:
        connection.sendall(b"AMQP\x00\x00\x09\x01")
        # AMQP connection.start is a method frame on channel 0.
        header = b""
        while len(header) < 7:
            part = connection.recv(7 - len(header))
            if not part:
                raise RuntimeError("AMQP connection closed before frame header")
            header += part
        frame_type, channel, size = struct.unpack("!BHI", header)
        if frame_type != 1 or channel != 0 or size < 4:
            raise RuntimeError("unexpected AMQP frame header")
        method = b""
        while len(method) < 4:
            part = connection.recv(4 - len(method))
            if not part:
                raise RuntimeError("AMQP connection closed before method")
            method += part
        if struct.unpack("!HH", method) != (10, 10):
            raise RuntimeError("expected AMQP connection.start")


def main() -> int:
    failures = 0
    for name, check in (
        ("postgres-internal", check_postgres),
        ("postgres-target", check_postgres),
        ("rabbitmq", check_rabbitmq),
    ):
        try:
            check(name)
        except (OSError, RuntimeError) as error:
            print(f"FAIL {name}: {error}", file=sys.stderr)
            failures += 1
        else:
            print(f"OK {name}: protocol reachable")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
