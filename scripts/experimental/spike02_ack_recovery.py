#!/usr/bin/env python3
"""Crash after durable claim and broker ack; recover from PostgreSQL state."""

import logging
import queue
import subprocess
import sys
import threading
import uuid
import warnings

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_confirm_loss import parameters, payload, publish
from spike02_global_admission import wait_blocked


def worker(queue_name, event_id, inbox_name, work_name):
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    with internal_connect() as internal:
        connection = pika.BlockingConnection(parameters("rabbitmq"))
        try:
            channel = connection.channel()
            method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
            if method is None or properties is None or properties.message_id != event_id or body != payload(event_id):
                raise RuntimeError("Expected worker delivery missing or invalid")
            internal.execute("BEGIN")
            try:
                internal.execute(sql.SQL("INSERT INTO {} (event_id) VALUES (%s)").format(inbox), (event_id,))
                internal.execute(sql.SQL("INSERT INTO {} (event_id, state, generation, owner) "
                                         "VALUES (%s, 'claimed', 1, 'worker_a')").format(work), (event_id,))
                internal.execute("COMMIT")
            except Exception:
                internal.execute("ROLLBACK")
                raise
            channel.basic_ack(method.delivery_tag)
            # A synchronous RPC on the same AMQP channel orders after basic.ack;
            # its reply establishes that RabbitMQ processed the earlier command.
            channel.queue_declare(queue=queue_name, passive=True)
            print("CLAIM_COMMITTED_AND_ACK_PROCESSED", flush=True)
            sys.stdin.readline()
            raise RuntimeError("Worker was not interrupted at the barrier")
        finally:
            if connection.is_open:
                connection.close()


def await_worker(process):
    lines = queue.Queue()

    def read():
        for line in process.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    try:
        line = lines.get(timeout=30)
    except queue.Empty as exc:
        raise RuntimeError("Worker did not reach ack barrier") from exc
    if line != "CLAIM_COMMITTED_AND_ACK_PROCESSED":
        raise RuntimeError(f"Unexpected worker result: {line}")
    print("OK Prise en charge persistée et acquittement traité par le broker", flush=True)


def recovery_statement(work):
    return sql.SQL("UPDATE {} SET state = 'recovering', generation = 2, owner = 'recovery' "
                   "WHERE event_id = %s AND state = 'claimed' AND generation = 1 AND owner = 'worker_a' "
                   "RETURNING state, generation").format(work)


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.recovery." + suffix
    queue_name = "synapsia.spike02.recovery.queue." + suffix
    inbox_name = "spike02_inbox_" + suffix
    work_name = "spike02_work_" + suffix
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    event_id = uuid.uuid4().hex
    connection = None
    channel = None
    process = None
    exchange_created = False
    queue_created = False
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(inbox))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id), "
                                    "state text NOT NULL, generation integer NOT NULL, owner text NOT NULL)")
                            .format(work, inbox))
            try:
                connection = pika.BlockingConnection(parameters("rabbitmq"))
                channel = connection.channel()
                channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
                exchange_created = True
                channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
                queue_created = True
                channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
                channel.confirm_delivery()
                publish(channel, exchange, event_id)
                print("CAS 1 — Crash après prise en charge et acquittement", flush=True)
                process = subprocess.Popen([sys.executable, __file__, "--worker", queue_name, event_id,
                                            inbox_name, work_name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, bufsize=1)
                await_worker(process)
                process.kill()
                process.wait(timeout=10)
                print("OK La fin du processus worker est confirmée", flush=True)
                expect(control.execute(sql.SQL("SELECT state, generation, owner FROM {} WHERE event_id = %s")
                                       .format(work), (event_id,)).fetchone(), ("claimed", 1, "worker_a"),
                       "Le travail pris en charge reste enregistré")
                method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
                if method is not None:
                    channel.basic_nack(method.delivery_tag, requeue=True)
                    raise RuntimeError("Unexpected broker redelivery after processed ack")
                print("OK Aucune nouvelle livraison disponible après l'acquittement", flush=True)

                print("CAS 2 — Deux récupérations concurrentes", flush=True)
                # This experiment establishes worker death explicitly; a missing
                # heartbeat alone is not considered authority to take over.
                with internal_connect() as first, internal_connect() as second:
                    first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
                    second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
                    first.execute("BEGIN")
                    result = first.execute(recovery_statement(work), (event_id,)).fetchone()
                    expect(result, ("recovering", 2), "Le premier récupérateur prépare la reprise")
                    outcome = queue.Queue()

                    def compete():
                        try:
                            second.execute("BEGIN")
                            result = second.execute(recovery_statement(work), (event_id,)).fetchone()
                            second.execute("COMMIT")
                            outcome.put((True, result))
                        except Exception as exc:
                            outcome.put((False, type(exc).__name__))

                    thread = threading.Thread(target=compete, daemon=True)
                    thread.start()
                    try:
                        wait_blocked(control, second_pid, first_pid)
                        first.execute("COMMIT")
                        try:
                            ok, result = outcome.get(timeout=30)
                        except queue.Empty as exc:
                            raise RuntimeError("Concurrent recovery timed out") from exc
                        if not ok:
                            raise RuntimeError("Concurrent recovery failed: " + result)
                        expect(result, None, "La seconde récupération ne prend pas le même travail")
                    finally:
                        if first.info.transaction_status != 0:
                            first.execute("ROLLBACK")
                        thread.join(timeout=10)
                expect(control.execute(sql.SQL("SELECT count(*), min(state), min(generation) FROM {}")
                                       .format(work)).fetchone(), (1, "recovering", 2),
                       "Un seul travail subsiste avec la génération de reprise")
                # Simulated successful work; there are no target writes in this test.
                expect(control.execute(sql.SQL("UPDATE {} SET state = 'done' WHERE event_id = %s "
                                               "AND state = 'recovering' AND generation = 2 RETURNING state")
                                       .format(work), (event_id,)).fetchone(), ("done",),
                       "La reprise simulée est finalisée")
                expect(control.execute(recovery_statement(work), (event_id,)).fetchone(), None,
                       "Une inspection périodique ne reprend pas le travail terminé")
                expect(control.execute(sql.SQL("SELECT count(*) FROM {}").format(inbox)).fetchone(), (1,),
                       "Un seul événement traité est conservé")
                print("Récupération expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
            finally:
                if process is not None:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=10)
                    process.stdin.close()
                    process.stdout.close()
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
        if len(sys.argv) == 6 and sys.argv[1] == "--worker":
            worker(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
