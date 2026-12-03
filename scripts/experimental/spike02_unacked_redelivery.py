#!/usr/bin/env python3
"""Interrupt consumers before and after durable claim, before RabbitMQ ack."""

import logging
import queue
import subprocess
import sys
import threading
import time
import uuid
import warnings

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_confirm_loss import parameters, payload, publish


def worker(queue_name, event_id, inbox_name, work_name, commit_before_crash):
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    with internal_connect() as internal:
        connection = pika.BlockingConnection(parameters("rabbitmq"))
        try:
            channel = connection.channel()
            method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
            if method is None or properties is None or properties.message_id != event_id or body != payload(event_id):
                raise RuntimeError("Expected original delivery missing or invalid")
            internal.execute("BEGIN")
            internal.execute(sql.SQL("INSERT INTO {} (event_id) VALUES (%s)").format(inbox), (event_id,))
            internal.execute(sql.SQL("INSERT INTO {} (event_id, state) VALUES (%s, 'claimed')").format(work), (event_id,))
            if commit_before_crash:
                internal.execute("COMMIT")
            print("READY_COMMITTED" if commit_before_crash else "READY_UNCOMMITTED", flush=True)
            # No acknowledgement is sent; the coordinator terminates the worker.
            sys.stdin.readline()
            raise RuntimeError("Worker was not interrupted at the barrier")
        finally:
            if connection.is_open:
                connection.close()


def await_worker(process, expected):
    lines = queue.Queue()

    def read():
        for line in process.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    try:
        line = lines.get(timeout=30)
    except queue.Empty as exc:
        raise RuntimeError("Worker did not reach delivery barrier") from exc
    if line != expected:
        raise RuntimeError(f"Expected {expected}, received {line}")
    print("OK " + line, flush=True)


def receive_redelivery(channel, queue_name, event_id):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
        if method is not None:
            if properties is None or properties.message_id != event_id or body != payload(event_id):
                channel.basic_nack(method.delivery_tag, requeue=True)
                raise RuntimeError("Unexpected message in dedicated test queue")
            if not method.redelivered:
                channel.basic_nack(method.delivery_tag, requeue=True)
                raise RuntimeError("Message is not marked as redelivered")
            print("OK RabbitMQ redélivre le message non acquitté", flush=True)
            return method
        time.sleep(0.1)
    raise RuntimeError("Redelivery was not observed within the deadline")


def claim_or_replay(internal, inbox, work, event_id):
    internal.execute("BEGIN")
    try:
        inserted = internal.execute(sql.SQL("INSERT INTO {} (event_id) VALUES (%s) "
                                            "ON CONFLICT (event_id) DO NOTHING RETURNING event_id").format(inbox),
                                    (event_id,)).fetchone()
        if inserted:
            internal.execute(sql.SQL("INSERT INTO {} (event_id, state) VALUES (%s, 'claimed')").format(work), (event_id,))
        else:
            existing = internal.execute(sql.SQL("SELECT state FROM {} WHERE event_id = %s").format(work),
                                        (event_id,)).fetchone()
            if existing != ("claimed",):
                raise RuntimeError("Existing inbox entry has no matching claim")
        internal.execute("COMMIT")
        return inserted is not None
    except Exception:
        internal.execute("ROLLBACK")
        raise


def run_case(channel, exchange, queue_name, control, inbox, work, inbox_name, work_name, after_commit):
    event_id = uuid.uuid4().hex
    publish(channel, exchange, event_id)
    process = subprocess.Popen([sys.executable, __file__, "--worker", queue_name, event_id,
                                inbox_name, work_name, "after" if after_commit else "before"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        await_worker(process, "READY_COMMITTED" if after_commit else "READY_UNCOMMITTED")
        expect(control.execute(sql.SQL("SELECT count(*) FROM {} WHERE event_id = %s").format(work),
                               (event_id,)).fetchone(), (1 if after_commit else 0,),
               "La visibilité de la prise en charge correspond à la frontière de commit")
        process.kill()
        process.wait(timeout=10)
        print("OK Le worker est interrompu avant acquittement", flush=True)
        method = receive_redelivery(channel, queue_name, event_id)
        inserted = claim_or_replay(control, inbox, work, event_id)
        expect(inserted, not after_commit,
               "La redélivrance crée ou retrouve la prise en charge selon le commit précédent")
        # Ack after the new claim commits or after observing the committed claim.
        channel.basic_ack(method.delivery_tag)
        channel.queue_declare(queue=queue_name, passive=True)
        expect(control.execute(sql.SQL("SELECT count(*) FROM {} WHERE event_id = %s").format(inbox),
                               (event_id,)).fetchone(), (1,), "Un seul identifiant inbox est persisté")
        expect(control.execute(sql.SQL("SELECT count(*) FROM {} WHERE event_id = %s").format(work),
                               (event_id,)).fetchone(), (1,), "Une seule prise en charge est persistée")
        method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
        if method is not None:
            channel.basic_nack(method.delivery_tag, requeue=True)
            raise RuntimeError("Unexpected additional delivery")
        print("OK Aucune livraison supplémentaire dans la file de test", flush=True)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        process.stdin.close()
        process.stdout.close()


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.redelivery." + suffix
    queue_name = "synapsia.spike02.redelivery.queue." + suffix
    inbox_name, work_name = "spike02_inbox_" + suffix, "spike02_work_" + suffix
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    connection = None
    channel = None
    exchange_created = False
    queue_created = False
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(inbox))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id), "
                                    "state text NOT NULL)").format(work, inbox))
            try:
                connection = pika.BlockingConnection(parameters("rabbitmq"))
                channel = connection.channel()
                channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
                exchange_created = True
                channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
                queue_created = True
                channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
                channel.confirm_delivery()
                print("CAS 1 — Crash avant commit de la prise en charge", flush=True)
                run_case(channel, exchange, queue_name, control, inbox, work, inbox_name, work_name, False)
                print("CAS 2 — Crash après commit, avant acquittement", flush=True)
                run_case(channel, exchange, queue_name, control, inbox, work, inbox_name, work_name, True)
                print("Redélivrance expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
            finally:
                if channel is not None and channel.is_open:
                    if queue_created:
                        channel.queue_delete(queue=queue_name)
                    if exchange_created:
                        channel.exchange_delete(exchange=exchange)
                if connection is not None and connection.is_open:
                    connection.close()
                control.execute(sql.SQL("DROP TABLE {}").format(work))
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(inbox))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="__main__")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    try:
        if len(sys.argv) == 7 and sys.argv[1] == "--worker" and sys.argv[6] in ("before", "after"):
            worker(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6] == "after")
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
