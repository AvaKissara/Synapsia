#!/usr/bin/env python3
"""Container-side phases for a controlled experimental RabbitMQ outage."""

import logging
import socket
import sys
import time
import uuid
import warnings

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_confirm_loss import parameters, payload, publish


def wait_amqp():
    # rabbitmq-diagnostics ping checks the node, not necessarily AMQP login.
    deadline = time.monotonic() + 45
    last_error = None
    while time.monotonic() < deadline:
        try:
            return pika.BlockingConnection(parameters("rabbitmq"))
        except (pika.exceptions.AMQPConnectionError, socket.gaierror) as exc:
            last_error = type(exc).__name__
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(2, remaining))
    raise RuntimeError(f"AMQP indisponible après attente bornée ({last_error})")


def main(phase, table_name, event_id):
    prefix = "spike02_broker_"
    if not table_name.startswith(prefix) or not table_name[len(prefix):].isalnum():
        raise RuntimeError("Invalid fixture table name")
    table = sql.Identifier(table_name)
    with internal_connect() as internal:
        if phase == "unavailable":
            for attempt in (1, 2):
                try:
                    connection = pika.BlockingConnection(parameters("rabbitmq"))
                # When the stopped Compose service has no DNS record, Pika may
                # expose socket.gaierror rather than an AMQPConnectionError.
                # This handler covers only the attempted RabbitMQ connection;
                # failures connecting to PostgreSQL remain test errors.
                except (pika.exceptions.AMQPConnectionError, socket.gaierror):
                    updated = internal.execute(sql.SQL("UPDATE {} SET publication_attempts = publication_attempts + 1 "
                                                       "WHERE event_id = %s AND state = 'pending' "
                                                       "RETURNING publication_attempts").format(table), (event_id,)).fetchone()
                    expect(updated, (attempt,), f"Tentative de publication {attempt} échouée et enregistrée")
                else:
                    connection.close()
                    raise RuntimeError("Broker unexpectedly available")
            expect(internal.execute(sql.SQL("SELECT state, publication_attempts, business_attempts FROM {} "
                                            "WHERE event_id = %s").format(table), (event_id,)).fetchone(),
                   ("pending", 2, 0), "L'événement reste récupérable et aucune tentative métier n'est consommée")
        elif phase == "available":
            expect(internal.execute(sql.SQL("SELECT state, publication_attempts, business_attempts FROM {} "
                                            "WHERE event_id = %s").format(table), (event_id,)).fetchone(),
                   ("pending", 2, 0), "L'état en attente a survécu à l'indisponibilité")
            suffix = uuid.uuid4().hex
            exchange = "synapsia.spike02.outage." + suffix
            queue_name = "synapsia.spike02.outage.queue." + suffix
            connection = wait_amqp()
            print("OK Connexion AMQP authentifiée après redémarrage", flush=True)
            channel = None
            exchange_created = False
            queue_created = False
            try:
                channel = connection.channel()
                channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
                exchange_created = True
                channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
                queue_created = True
                channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
                channel.confirm_delivery()
                publish(channel, exchange, event_id)
                updated = internal.execute(sql.SQL("UPDATE {} SET state = 'published', "
                                                   "publication_attempts = publication_attempts + 1 "
                                                   "WHERE event_id = %s AND state = 'pending' RETURNING state, "
                                                   "publication_attempts, business_attempts").format(table),
                                           (event_id,)).fetchone()
                expect(updated, ("published", 3, 0), "La publication confirmée ne consomme aucune tentative métier")
                method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
                if method is None or properties is None:
                    raise RuntimeError("Confirmed publication missing in test queue")
                expect(properties.message_id, event_id, "La file reçoit le même identifiant d'événement")
                expect(body, payload(event_id), "Le contenu de la publication est conforme")
                channel.basic_ack(method.delivery_tag)
                channel.queue_declare(queue=queue_name, passive=True)
                expect(internal.execute(sql.SQL("SELECT publication_attempts, business_attempts FROM {} "
                                                "WHERE event_id = %s").format(table), (event_id,)).fetchone(),
                       (3, 0), "Les compteurs restent distincts après vérification de la file")
            finally:
                if channel is not None and channel.is_open:
                    if queue_created:
                        channel.queue_delete(queue=queue_name)
                    if exchange_created:
                        channel.exchange_delete(exchange=exchange)
                if connection.is_open:
                    connection.close()
        else:
            raise RuntimeError("Invalid phase")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="__main__")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    try:
        if len(sys.argv) != 4:
            raise RuntimeError("Invalid arguments")
        main(sys.argv[1], sys.argv[2], sys.argv[3])
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
