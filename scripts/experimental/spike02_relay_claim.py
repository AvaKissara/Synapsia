#!/usr/bin/env python3
"""Concurrent outbox relay claims and recovery after lost publisher confirmation."""

import logging
import subprocess
import sys
import uuid
import warnings
from pathlib import Path

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_confirm_loss import await_relay, consume, parameters, publish


def claim(conn, table, owner):
    row = conn.execute(sql.SQL("SELECT event_id, generation FROM {} WHERE state = 'pending' "
                               "ORDER BY event_id FOR UPDATE SKIP LOCKED LIMIT 1").format(table)).fetchone()
    if row is None:
        return None
    updated = conn.execute(sql.SQL("UPDATE {} SET state = 'in_flight', owner = %s, generation = generation + 1 "
                                   "WHERE event_id = %s AND state = 'pending' RETURNING event_id, generation")
                           .format(table), (owner, row[0])).fetchone()
    if updated is None:
        raise RuntimeError("Outbox claim changed unexpectedly")
    return updated


def mark_published(conn, table, event_id, owner, generation):
    return conn.execute(sql.SQL("UPDATE {} SET state = 'published' WHERE event_id = %s AND state = 'in_flight' "
                                "AND owner = %s AND generation = %s RETURNING state").format(table),
                        (event_id, owner, generation)).fetchone()


def claim_with_competitor(control, table, event_id):
    with internal_connect() as first, internal_connect() as second:
        first.execute("BEGIN")
        expect(claim(first, table, "relay_a"), (event_id, 1), "Le premier relais réserve l'événement")
        second.execute("BEGIN")
        expect(claim(second, table, "relay_b"), None, "Le second relais ignore la ligne verrouillée")
        second.execute("COMMIT")
        first.execute("COMMIT")
        second.execute("BEGIN")
        expect(claim(second, table, "relay_b"), None, "Le second relais ne reprend pas une réservation active")
        second.execute("COMMIT")
    expect(control.execute(sql.SQL("SELECT state, owner, generation FROM {} WHERE event_id = %s").format(table),
                           (event_id,)).fetchone(), ("in_flight", "relay_a", 1),
           "La réservation unique est durable")


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.relay." + suffix
    queue_name = "synapsia.spike02.relay.queue." + suffix
    outbox = sql.Identifier("spike02_relay_outbox_" + suffix)
    inbox = sql.Identifier("spike02_relay_inbox_" + suffix)
    work = sql.Identifier("spike02_relay_work_" + suffix)
    first_event, second_event = uuid.uuid4().hex, uuid.uuid4().hex
    connection = None
    channel = None
    relay = None
    exchange_created = False
    queue_created = False
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY, state text NOT NULL, "
                                "owner text, generation integer NOT NULL)").format(outbox))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(inbox))
            try:
                control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id))")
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
                    print("CAS 1 — Réservations concurrentes d'un événement", flush=True)
                    control.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'pending', NULL, 0)").format(outbox), (first_event,))
                    claim_with_competitor(control, outbox, first_event)
                    publish(channel, exchange, first_event)
                    expect(mark_published(control, outbox, first_event, "relay_a", 1), ("published",),
                           "Le relais autorisé enregistre la publication confirmée")
                    expect(consume(channel, queue_name, first_event, control, inbox, work), True,
                           "Une prise en charge est créée pour le premier événement")

                    print("CAS 2 — Confirmation perdue et reprise de la réservation", flush=True)
                    control.execute(sql.SQL("INSERT INTO {} VALUES (%s, 'pending', NULL, 0)").format(outbox), (second_event,))
                    claim_with_competitor(control, outbox, second_event)
                    relay_script = Path(__file__).with_name("spike02_confirm_loss.py")
                    relay = subprocess.Popen([sys.executable, str(relay_script), "--relay", exchange, second_event],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, text=True, bufsize=1)
                    await_relay(relay)
                    relay.kill()
                    relay.wait(timeout=10)
                    print("OK Fin du relais initial confirmée après perte de confirmation", flush=True)
                    expect(control.execute(sql.SQL("SELECT state, owner, generation FROM {} WHERE event_id = %s")
                                           .format(outbox), (second_event,)).fetchone(), ("in_flight", "relay_a", 1),
                           "L'événement reste en cours et n'est pas déclaré publié")
                    # Explicitly observed relay process termination is a test
                    # precondition; a timeout alone is not used as proof here.
                    reset = sql.SQL("UPDATE {} SET state = 'pending', owner = NULL WHERE event_id = %s "
                                    "AND state = 'in_flight' AND owner = 'relay_a' AND generation = 1 RETURNING state")
                    expect(control.execute(reset.format(outbox), (second_event,)).fetchone(), ("pending",),
                           "La réservation abandonnée est rendue récupérable")
                    with internal_connect() as replacement:
                        replacement.execute("BEGIN")
                        expect(claim(replacement, outbox, "relay_b"), (second_event, 2),
                               "Le relais de reprise obtient une nouvelle génération")
                        replacement.execute("COMMIT")
                    expect(mark_published(control, outbox, second_event, "relay_a", 1), None,
                           "L'ancienne génération ne peut pas finaliser la publication")
                    publish(channel, exchange, second_event)
                    expect(mark_published(control, outbox, second_event, "relay_b", 2), ("published",),
                           "La republication confirmée est enregistrée par le relais courant")
                    expect(consume(channel, queue_name, second_event, control, inbox, work), True,
                           "La première livraison crée la prise en charge")
                    expect(consume(channel, queue_name, second_event, control, inbox, work), False,
                           "La seconde livraison est dédupliquée")
                    expect(control.execute(sql.SQL("SELECT count(*) FROM {} WHERE event_id = %s").format(work),
                                           (second_event,)).fetchone(), (1,), "Un seul travail est conservé")
                    print("Réservations expérimentales ; SPIKE-02 reste non qualifié.", flush=True)
                finally:
                    if relay is not None:
                        if relay.poll() is None:
                            relay.kill()
                            relay.wait(timeout=10)
                        relay.stdin.close()
                        relay.stdout.close()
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
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(outbox))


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
