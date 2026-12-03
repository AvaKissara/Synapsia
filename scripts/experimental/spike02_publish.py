#!/usr/bin/env python3
"""Publish two synthetic outbox events with confirms and mandatory routing."""

import json
import sys
import uuid
from pathlib import Path

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.exchange." + suffix
    queue_name = "synapsia.spike02.queue." + suffix
    table = sql.Identifier("spike02_outbox_" + suffix)
    routed_id = uuid.uuid4().hex
    unrouted_id = uuid.uuid4().hex
    rabbit_password = Path("/run/secrets/rabbitmq_password").read_text(encoding="utf-8").strip()
    params = pika.ConnectionParameters(host="rabbitmq", port=5672, virtual_host="/",
                                       credentials=pika.PlainCredentials("synapsia_experimental", rabbit_password),
                                       connection_attempts=1, socket_timeout=10, blocked_connection_timeout=10)
    with internal_connect() as internal:
        internal.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, route text NOT NULL, state text NOT NULL)")
                         .format(table))
        connection = None
        channel = None
        exchange_created = False
        queue_created = False
        try:
            internal.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'routed', 'pending'), (%s, 'missing', 'pending')")
                             .format(table), (routed_id, unrouted_id))
            expect(internal.execute(sql.SQL("SELECT count(*) FROM {} WHERE state = 'pending'").format(table)).fetchone(),
                   (2,), "Deux événements synthétiques sont persistés en attente")
            connection = pika.BlockingConnection(params)
            channel = connection.channel()
            channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
            exchange_created = True
            channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
            queue_created = True
            channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="routed")
            channel.confirm_delivery()

            print("CAS 1 — Message routé et confirmé", flush=True)
            body = json.dumps({"event_id": routed_id}, separators=(",", ":")).encode("utf-8")
            channel.basic_publish(exchange=exchange, routing_key="routed", body=body, mandatory=True,
                                  properties=pika.BasicProperties(message_id=routed_id, delivery_mode=2,
                                                                  content_type="application/json"))
            updated = internal.execute(sql.SQL("UPDATE {} SET state = 'published' WHERE id = %s AND state = 'pending' "
                                               "RETURNING state").format(table), (routed_id,)).fetchone()
            expect(updated, ("published",), "La confirmation routée permet de marquer la publication")
            method, properties, received = channel.basic_get(queue=queue_name, auto_ack=False)
            if method is None or properties is None:
                raise RuntimeError("Confirmed routed message was not found in the expected queue")
            expect(properties.message_id, routed_id, "La file attendue contient le bon identifiant")
            expect(received, body, "Le contenu synthétique correspond")
            channel.basic_ack(method.delivery_tag)

            print("CAS 2 — Message mandatory sans route", flush=True)
            missing_body = json.dumps({"event_id": unrouted_id}, separators=(",", ":")).encode("utf-8")
            try:
                channel.basic_publish(exchange=exchange, routing_key="missing", body=missing_body, mandatory=True,
                                      properties=pika.BasicProperties(message_id=unrouted_id, delivery_mode=2,
                                                                      content_type="application/json"))
            except pika.exceptions.UnroutableError as exc:
                if len(exc.messages) != 1:
                    raise RuntimeError("Unexpected returned-message count") from exc
                returned = exc.messages[0]
                expect(returned.method.reply_code, 312, "Le broker retourne le message non routé")
                expect(returned.properties.message_id, unrouted_id, "Le retour correspond au bon événement")
                expect(returned.body, missing_body, "Le contenu retourné est correct")
            else:
                raise RuntimeError("Unroutable mandatory message was not returned")
            result = internal.execute(sql.SQL("UPDATE {} SET state = 'unroutable' WHERE id = %s AND state = 'pending' "
                                              "RETURNING state").format(table), (unrouted_id,)).fetchone()
            expect(result, ("unroutable",), "Le message non routé reste visible et non publié")
            expect(internal.execute(sql.SQL("SELECT count(*) FROM {} WHERE id = %s AND state = 'published'").format(table),
                                    (unrouted_id,)).fetchone(), (0,), "Le retour n'est pas classé comme publication réussie")
            method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
            if method is not None:
                channel.basic_nack(method.delivery_tag, requeue=True)
                raise RuntimeError("Unexpected message in the test queue")
            print("OK Aucun message non routé dans la file de test", flush=True)
            print(f"Pika {pika.__version__} ; SPIKE-02 reste non qualifié.", flush=True)
        finally:
            if channel is not None and channel.is_open:
                if queue_created:
                    channel.queue_delete(queue=queue_name)
                if exchange_created:
                    channel.exchange_delete(exchange=exchange)
            if connection is not None and connection.is_open:
                connection.close()
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
