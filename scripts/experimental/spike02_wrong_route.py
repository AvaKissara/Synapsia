#!/usr/bin/env python3
"""Demonstrate mandatory publisher confirmation with a wrong queue binding."""

import logging
import sys
import uuid
import warnings

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_confirm_loss import parameters, payload, publish


def get_message(channel, queue_name, event_id):
    method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
    if method is None or properties is None:
        raise RuntimeError("Expected test message missing")
    if properties.message_id != event_id or body != payload(event_id):
        channel.basic_nack(method.delivery_tag, requeue=True)
        raise RuntimeError("Unexpected message in dedicated test queue")
    return method


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.route." + suffix
    expected_queue = "synapsia.spike02.route.expected." + suffix
    other_queue = "synapsia.spike02.route.other." + suffix
    table = sql.Identifier("spike02_route_" + suffix)
    event_id = uuid.uuid4().hex
    connection = None
    channel = None
    exchange_created = False
    queues_created = []
    with internal_connect() as internal:
        internal.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY, state text NOT NULL)").format(table))
        try:
            internal.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'pending')").format(table), (event_id,))
            connection = pika.BlockingConnection(parameters("rabbitmq"))
            channel = connection.channel()
            channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
            exchange_created = True
            for name in (expected_queue, other_queue):
                channel.queue_declare(queue=name, durable=True, exclusive=False, auto_delete=False)
                queues_created.append(name)
            # Deliberately bind the wrong isolated test queue only.
            channel.queue_bind(queue=other_queue, exchange=exchange, routing_key="work")
            channel.confirm_delivery()
            print("CAS 1 — Confirmation malgré un routage vers la mauvaise file", flush=True)
            publish(channel, exchange, event_id)
            print("OK La publication mandatory est confirmée sans retour", flush=True)
            method, _, _ = channel.basic_get(queue=expected_queue, auto_ack=False)
            if method is not None:
                channel.basic_nack(method.delivery_tag, requeue=True)
                raise RuntimeError("Message unexpectedly present in expected queue")
            print("OK La file attendue ne contient pas l'événement", flush=True)
            misplaced = get_message(channel, other_queue, event_id)
            print("OK L'événement a été observé dans l'autre file expérimentale", flush=True)
            channel.basic_ack(misplaced.delivery_tag)
            channel.queue_declare(queue=other_queue, passive=True)
            expect(internal.execute(sql.SQL("UPDATE {} SET state = 'blocked_topology' "
                                            "WHERE event_id = %s AND state = 'pending' RETURNING state").format(table),
                                    (event_id,)).fetchone(), ("blocked_topology",),
                   "Le résultat expérimental reste bloqué malgré la confirmation")

            print("CAS 2 — Correction de la topologie de test et republication", flush=True)
            channel.queue_unbind(queue=other_queue, exchange=exchange, routing_key="work")
            channel.queue_bind(queue=expected_queue, exchange=exchange, routing_key="work")
            expect(internal.execute(sql.SQL("UPDATE {} SET state = 'pending' WHERE event_id = %s "
                                            "AND state = 'blocked_topology' RETURNING state").format(table),
                                    (event_id,)).fetchone(), ("pending",), "L'événement peut être retenté")
            publish(channel, exchange, event_id)
            delivered = get_message(channel, expected_queue, event_id)
            print("OK La file attendue contient le même identifiant et le bon contenu", flush=True)
            channel.basic_ack(delivered.delivery_tag)
            channel.queue_declare(queue=expected_queue, passive=True)
            expect(internal.execute(sql.SQL("UPDATE {} SET state = 'published' WHERE event_id = %s "
                                            "AND state = 'pending' RETURNING state").format(table),
                                    (event_id,)).fetchone(), ("published",), "Le scénario enregistre la publication vérifiée")
            print("Routage expérimental ; SPIKE-02 reste non qualifié.", flush=True)
        finally:
            if channel is not None and channel.is_open:
                for name in reversed(queues_created):
                    channel.queue_delete(queue=name)
                if exchange_created:
                    channel.exchange_delete(exchange=exchange)
            if connection is not None and connection.is_open:
                connection.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="__main__")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
