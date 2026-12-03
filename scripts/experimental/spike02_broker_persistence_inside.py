#!/usr/bin/env python3
"""Prepare or verify dedicated durable messages across broker restart."""

import logging
import sys
import warnings

from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_broker_outage_inside import wait_amqp
from spike02_confirm_loss import payload, publish


def main(phase, suffix):
    if len(suffix) != 32 or any(ch not in "0123456789abcdef" for ch in suffix):
        raise RuntimeError("Invalid fixture suffix")
    exchange = "synapsia.spike02.persistence." + suffix
    queue_name = "synapsia.spike02.persistence.queue." + suffix
    table = sql.Identifier("spike02_persistence_" + suffix)
    with internal_connect() as internal:
        events = internal.execute(sql.SQL("SELECT event_id, state FROM {} ORDER BY event_id").format(table)).fetchall()
        if len(events) != 2:
            raise RuntimeError("Expected two synthetic events")
        connection = wait_amqp()
        try:
            channel = connection.channel()
            if phase == "prepare":
                expect([state for _, state in events], ["pending", "pending"], "Deux événements sont en attente")
                channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
                channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
                channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
                channel.confirm_delivery()
                for event_id, _ in events:
                    publish(channel, exchange, event_id)
                    updated = internal.execute(sql.SQL("UPDATE {} SET state = 'published' WHERE event_id = %s "
                                                       "AND state = 'pending' RETURNING state").format(table),
                                               (event_id,)).fetchone()
                    expect(updated, ("published",), "La publication confirmée est enregistrée")
                count = channel.queue_declare(queue=queue_name, passive=True).method.message_count
                expect(count, 2, "Deux messages attendent dans la file durable avant arrêt")
                print("OK File et exchange conservés pour le redémarrage", flush=True)
            elif phase == "verify":
                expect([state for _, state in events], ["published", "published"],
                       "Les deux publications sont toujours enregistrées en base")
                count = channel.queue_declare(queue=queue_name, passive=True).method.message_count
                expect(count, 2, "Les deux messages sont présents après redémarrage")
                expected_ids = {event_id for event_id, _ in events}
                received_ids = set()
                for _ in range(2):
                    method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
                    if method is None or properties is None or properties.message_id not in expected_ids:
                        raise RuntimeError("Unexpected message in persistence queue")
                    if properties.message_id in received_ids or body != payload(properties.message_id):
                        raise RuntimeError("Duplicate or incorrect persisted message")
                    received_ids.add(properties.message_id)
                    channel.basic_ack(method.delivery_tag)
                channel.queue_declare(queue=queue_name, passive=True)
                expect(received_ids, expected_ids, "Les deux identifiants et contenus sont retrouvés sans doublon")
                method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
                if method is not None:
                    channel.basic_nack(method.delivery_tag, requeue=True)
                    raise RuntimeError("Unexpected extra message")
                print("OK Aucun message supplémentaire dans la file", flush=True)
                channel.queue_delete(queue=queue_name)
                channel.exchange_delete(exchange=exchange)
                print("OK Topologie expérimentale supprimée après vérification", flush=True)
            else:
                raise RuntimeError("Invalid phase")
        finally:
            if connection.is_open:
                connection.close()


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="__main__")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    try:
        if len(sys.argv) != 3:
            raise RuntimeError("Invalid arguments")
        main(sys.argv[1], sys.argv[2])
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
