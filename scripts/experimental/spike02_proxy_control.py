#!/usr/bin/env python3
"""Line-controlled local proxy for a future .NET commit-disconnect probe.

Only use against an isolated synthetic PostgreSQL instance with TLS disabled.
"""
import argparse
import sys

from spike01_commit_disconnect import Proxy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    proxy = Proxy(host=args.host, host_port=args.port)
    try:
        print(f"READY {proxy.port}", flush=True)
        for line in sys.stdin:
            command = line.strip()
            if command == "ARM":
                proxy.intercept_commit.set()
                print("ARMED", flush=True)
            elif command == "WAIT":
                if proxy.commit_response_seen.wait(timeout=10):
                    print("COMMIT_RESPONSE_INTERCEPTED", flush=True)
                else:
                    print("TIMEOUT", flush=True)
            elif command == "CLOSE":
                proxy.close()
                print("CLOSED", flush=True)
                return 0
            else:
                print("ERROR unknown command", flush=True)
                return 2
        return 0
    finally:
        proxy.close()


if __name__ == "__main__":
    sys.exit(main())
