#!/usr/bin/env python3
"""Intercept one RabbitMQ publisher ack, republish, and deduplicate durable work."""

import json
import logging
import queue
import socket
import struct
import subprocess
import sys
import threading
import uuid
import warnings
from pathlib import Path

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect


class ConfirmProxy:
    def __init__(self):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.closed = threading.Event()
        self.ack_seen = threading.Event()
        self.sockets = []
        self.guard = threading.Lock()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        try:
            client, _ = self.listener.accept()
            server = socket.create_connection(("rabbitmq", 5672), timeout=10)
            server.settimeout(None)
            with self.guard:
                if self.closed.is_set():
                    client.close()
                    server.close()
                    return
                self.sockets.extend((client, server))
            threading.Thread(target=self._forward, args=(client, server), daemon=True).start()
            self._responses(server, client)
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

    def _responses(self, source, destination):
        # AMQP frames: type(1), channel(2), size(4), payload, frame-end(1).
        buffer = bytearray()
        try:
            while not self.closed.is_set():
                data = source.recv(65536)
                if not data:
                    break
                buffer.extend(data)
                while len(buffer) >= 7:
                    size = struct.unpack("!I", buffer[3:7])[0]
                    if size > 16 * 1024 * 1024:
                        raise RuntimeError("Invalid AMQP frame length")
                    total = 8 + size
                    if len(buffer) < total:
                        break
                    frame = bytes(buffer[:total])
                    del buffer[:total]
                    if frame[-1] != 0xCE:
                        raise RuntimeError("Invalid AMQP frame end")
                    # Basic.Ack is class 60, method 80. The relay publishes a
                    # single message and performs no consumer acknowledgements.
                    if frame[0] == 1 and size >= 4 and frame[7:11] == struct.pack("!HH", 60, 80):
                        self.ack_seen.set()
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


def parameters(host, port=5672):
    password = Path("/run/secrets/rabbitmq_password").read_text(encoding="utf-8").strip()
    return pika.ConnectionParameters(host=host, port=port, virtual_host="/",
                                     credentials=pika.PlainCredentials("synapsia_experimental", password),
                                     connection_attempts=1, socket_timeout=10, blocked_connection_timeout=10)


def payload(event_id):
    return json.dumps({"event_id": event_id}, separators=(",", ":")).encode("utf-8")


def publish(channel, exchange, event_id):
    channel.basic_publish(exchange=exchange, routing_key="work", body=payload(event_id), mandatory=True,
                          properties=pika.BasicProperties(message_id=event_id, delivery_mode=2,
                                                          content_type="application/json"))


def relay(exchange, event_id):
    proxy = ConfirmProxy()
    connection = None
    try:
        connection = pika.BlockingConnection(parameters("127.0.0.1", proxy.port))
        channel = connection.channel()
        channel.confirm_delivery()
        try:
            publish(channel, exchange, event_id)
        except pika.exceptions.AMQPError:
            if not proxy.ack_seen.wait(timeout=10):
                raise RuntimeError("Publisher confirmation was not intercepted")
            print("PUBLISHER_CONFIRM_LOST", flush=True)
        else:
            raise RuntimeError("Publisher unexpectedly received the confirmation")
        # The coordinator interrupts the relay before it can record publication.
        sys.stdin.readline()
        raise RuntimeError("Relay was not interrupted at the barrier")
    finally:
        if connection is not None and connection.is_open:
            connection.close()
        proxy.close()


def await_relay(process):
    lines = queue.Queue()

    def read():
        for line in process.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    try:
        line = lines.get(timeout=30)
    except queue.Empty as exc:
        raise RuntimeError("Relay did not reach confirmation-loss barrier") from exc
    if line != "PUBLISHER_CONFIRM_LOST":
        raise RuntimeError(f"Unexpected relay result: {line}")
    print("OK La confirmation du broker est interceptée avant réception par le relais", flush=True)


def consume(channel, queue_name, event_id, internal, inbox, work):
    method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
    if method is None or properties is None:
        raise RuntimeError("Expected delivery missing")
    expect(properties.message_id, event_id, "La livraison conserve l'identifiant stable")
    expect(body, payload(event_id), "Le contenu de la livraison est conforme")
    internal.execute("BEGIN")
    try:
        inserted = internal.execute(sql.SQL("INSERT INTO {} (event_id) VALUES (%s) "
                                            "ON CONFLICT (event_id) DO NOTHING RETURNING event_id").format(inbox),
                                    (event_id,)).fetchone()
        if inserted:
            internal.execute(sql.SQL("INSERT INTO {} (event_id) VALUES (%s)").format(work), (event_id,))
        internal.execute("COMMIT")
    except Exception:
        internal.execute("ROLLBACK")
        raise
    # Ack only after durable inbox + work commit (or the committed duplicate check).
    channel.basic_ack(method.delivery_tag)
    return inserted is not None


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.confirm." + suffix
    queue_name = "synapsia.spike02.confirm.queue." + suffix
    outbox = sql.Identifier("spike02_outbox_" + suffix)
    inbox = sql.Identifier("spike02_inbox_" + suffix)
    work = sql.Identifier("spike02_work_" + suffix)
    event_id = uuid.uuid4().hex
    connection = None
    channel = None
    relay_process = None
    exchange_created = False
    queue_created = False
    with internal_connect() as internal:
        internal.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY, state text NOT NULL)").format(outbox))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(inbox))
            try:
                internal.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id))")
                                 .format(work, inbox))
                try:
                    internal.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'pending')").format(outbox), (event_id,))
                    connection = pika.BlockingConnection(parameters("rabbitmq"))
                    channel = connection.channel()
                    channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
                    exchange_created = True
                    channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
                    queue_created = True
                    channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
                    channel.confirm_delivery()
                    print("CAS 1 — Confirmation perdue après publication", flush=True)
                    relay_process = subprocess.Popen([sys.executable, __file__, "--relay", exchange, event_id],
                                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
                    await_relay(relay_process)
                    relay_process.kill()
                    relay_process.wait(timeout=10)
                    expect(internal.execute(sql.SQL("SELECT state FROM {} WHERE event_id = %s").format(outbox),
                                            (event_id,)).fetchone(), ("pending",),
                           "L'événement reste en attente après interruption du relais")
                    print("CAS 2 — Republication et déduplication", flush=True)
                    publish(channel, exchange, event_id)
                    expect(internal.execute(sql.SQL("UPDATE {} SET state = 'published' WHERE event_id = %s "
                                                   "AND state = 'pending' RETURNING state").format(outbox),
                                            (event_id,)).fetchone(), ("published",),
                           "La republication confirmée est enregistrée")
                    expect(consume(channel, queue_name, event_id, internal, inbox, work), True,
                           "La première livraison crée une prise en charge durable")
                    expect(consume(channel, queue_name, event_id, internal, inbox, work), False,
                           "La seconde livraison est dédupliquée")
                    expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(inbox)).fetchone(), (1,),
                           "Un seul identifiant est conservé dans l'inbox")
                    expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(work)).fetchone(), (1,),
                           "Une seule prise en charge est créée")
                    method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
                    if method is not None:
                        channel.basic_nack(method.delivery_tag, requeue=True)
                        raise RuntimeError("Unexpected extra message")
                    print("OK Aucune livraison supplémentaire dans la file de test", flush=True)
                    print("Prise en charge expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
                finally:
                    if relay_process is not None:
                        if relay_process.poll() is None:
                            relay_process.kill()
                            relay_process.wait(timeout=10)
                        relay_process.stdin.close()
                        relay_process.stdout.close()
                    if channel is not None and channel.is_open:
                        if queue_created:
                            channel.queue_delete(queue=queue_name)
                        if exchange_created:
                            channel.exchange_delete(exchange=exchange)
                    if connection is not None and connection.is_open:
                        connection.close()
                    internal.execute(sql.SQL("DROP TABLE {}").format(work))
            finally:
                internal.execute(sql.SQL("DROP TABLE {}").format(inbox))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(outbox))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="__main__")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    try:
        if len(sys.argv) == 4 and sys.argv[1] == "--relay":
            relay(sys.argv[2], sys.argv[3])
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
