#!/usr/bin/env python3
"""Drop a local PostgreSQL proxy before COMMIT or before its response reaches the client."""

import secrets
import socket
import struct
import sys
import threading
import uuid
from pathlib import Path

class Proxy:
    def __init__(self, host="postgres-target", host_port=5432):
        self.host = host
        self.host_port = host_port
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.closed = threading.Event()
        self.intercept_commit = threading.Event()
        self.commit_response_seen = threading.Event()
        self.sockets = []
        self.guard = threading.Lock()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            client, _ = self.listener.accept()
            server = socket.create_connection((self.host, self.host_port), timeout=10)
            server.settimeout(None)
            with self.guard:
                if self.closed.is_set():
                    client.close()
                    server.close()
                    return
                self.sockets.extend((client, server))
            threading.Thread(target=self._forward, args=(client, server), daemon=True).start()
            self._read_responses(server, client)
        except OSError:
            self.close()

    def _forward(self, source, destination):
        try:
            while not self.closed.is_set():
                data = source.recv(65536)
                if not data:
                    break
                destination.sendall(data)
        except OSError:
            pass
        finally:
            self.close()

    def _read_responses(self, source, destination):
        # With SSL explicitly disabled, PostgreSQL backend messages have a
        # one-byte type followed by a four-byte length and message payload.
        buffer = bytearray()
        try:
            while not self.closed.is_set():
                data = source.recv(65536)
                if not data:
                    break
                buffer.extend(data)
                while len(buffer) >= 5:
                    length = struct.unpack("!I", buffer[1:5])[0]
                    if length < 4 or length > 16 * 1024 * 1024:
                        raise RuntimeError("Invalid backend protocol frame")
                    size = 1 + length
                    if len(buffer) < size:
                        break
                    frame = bytes(buffer[:size])
                    del buffer[:size]
                    if self.intercept_commit.is_set() and frame[:1] == b"C" and frame[5:] == b"COMMIT\x00":
                        self.commit_response_seen.set()
                        self.close()
                        return
                    destination.sendall(frame)
        except (OSError, RuntimeError):
            pass
        finally:
            self.close()

    def close(self):
        with self.guard:
            if self.closed.is_set():
                return
            self.closed.set()
            for item in self.sockets:
                try:
                    item.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                item.close()
            self.listener.close()


def connect(password, port=5432, host="postgres-target"):
    import psycopg

    return psycopg.connect(host=host, port=port, dbname="synapsia_target", user="synapsia_writer",
                           password=password, sslmode="disable", connect_timeout=10,
                           autocommit=True, cursor_factory=psycopg.ClientCursor)


def case(password, after_commit):
    import psycopg
    from spike01_sqlalchemy import LOCK_KEY, expect

    row_id = secrets.randbelow(2**62) + 1
    name = "spike01_wire_" + uuid.uuid4().hex
    proxy = Proxy()
    worker = None
    try:
        worker = connect(password, proxy.port, "127.0.0.1")
        expect(worker.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0], True,
               "Le client détient le verrou de session")
        worker.execute("BEGIN")
        worker.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                       (row_id, name))
        with connect(password) as observer:
            expect(observer.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                    (row_id,)).fetchone()[0], 0, "La ligne non validée est invisible")
            if after_commit:
                proxy.intercept_commit.set()
            else:
                proxy.close()
                print("OK Canal fermé avant l'envoi de COMMIT", flush=True)
            try:
                worker.execute("COMMIT")
            except psycopg.Error:
                print("OK Le client n'a pas reçu de confirmation de commit", flush=True)
            else:
                raise RuntimeError("Le client a reçu une confirmation inattendue")
            if after_commit:
                expect(proxy.commit_response_seen.wait(timeout=10), True,
                       "Le proxy a intercepté la réponse COMMIT de PostgreSQL")
            observer.execute("SET statement_timeout = '10s'")
            observer.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
            try:
                count, value = observer.execute(
                    "SELECT count(*), min(name) FROM public.experimental_clients WHERE client_id = %s",
                    (row_id,),
                ).fetchone()
                expect(count, 1 if after_commit else 0,
                       "La lecture indépendante constate l'effet attendu sous verrou")
                if after_commit:
                    expect(value, name, "La ligne constatée est conforme")
            finally:
                observer.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        print(f"Identifiant synthétique : {row_id}", flush=True)
    finally:
        if worker is not None:
            worker.close()
        proxy.close()


def main():
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    print("CAS 1 — Coupure avant envoi du commit", flush=True)
    case(password, after_commit=False)
    print("CAS 2 — Réponse du commit interceptée", flush=True)
    case(password, after_commit=True)
    print("Proxy local expérimental ; SPIKE-01 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
