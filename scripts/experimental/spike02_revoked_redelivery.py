#!/usr/bin/env python3
"""Revoke an admitted execution and deliver its existing event twice."""

import logging
import sys
import uuid
import warnings

import pika
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike02_confirm_loss import parameters, payload, publish


def request(conn, tables, key, fingerprint):
    slot = conn.execute(sql.SQL("SELECT execution_id FROM {} WHERE id = 1 FOR UPDATE").format(tables["slot"]))
    slot = slot.fetchone()
    if slot is None:
        raise RuntimeError("Slot missing")
    existing = conn.execute(sql.SQL("SELECT id, fingerprint, state FROM {} WHERE request_key = %s")
                            .format(tables["execution"]), (key,)).fetchone()
    if existing is not None:
        return ("REPLAY", existing[0], existing[2]) if existing[1] == fingerprint else ("CONFLICT", None, None)
    approval = conn.execute(sql.SQL("SELECT consumed, status FROM {} WHERE id = 1 FOR UPDATE")
                            .format(tables["approval"])).fetchone()
    if approval is None:
        raise RuntimeError("Approval missing")
    if approval != (False, "approved") or slot[0] is not None:
        return "DENIED", None, None
    execution_id, event_id = uuid.uuid4().hex, uuid.uuid4().hex
    conn.execute(sql.SQL("INSERT INTO {} (id, request_key, fingerprint, state) VALUES (%s, %s, %s, 'queued')")
                 .format(tables["execution"]), (execution_id, key, fingerprint))
    conn.execute(sql.SQL("UPDATE {} SET consumed = true WHERE id = 1").format(tables["approval"]))
    conn.execute(sql.SQL("UPDATE {} SET execution_id = %s WHERE id = 1").format(tables["slot"]), (execution_id,))
    conn.execute(sql.SQL("INSERT INTO {} (event_id, execution_id) VALUES (%s, %s)").format(tables["outbox"]),
                 (event_id, execution_id))
    return "ACCEPTED", execution_id, event_id


def handle(channel, queue_name, conn, tables, event_id, execution_id):
    method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
    if method is None or properties is None or properties.message_id != event_id or body != payload(event_id):
        raise RuntimeError("Expected test delivery missing or invalid")
    conn.execute("BEGIN")
    try:
        state = conn.execute(sql.SQL("SELECT state FROM {} WHERE id = %s FOR UPDATE").format(tables["execution"]),
                             (execution_id,)).fetchone()
        if state != ("cancelled_before_write",):
            raise RuntimeError("Revoked execution is not terminal")
        inserted = conn.execute(sql.SQL("INSERT INTO {} (event_id, disposition) VALUES (%s, 'cancelled') "
                                        "ON CONFLICT (event_id) DO NOTHING RETURNING event_id").format(tables["inbox"]),
                                (event_id,)).fetchone()
        # A cancelled execution never creates a work item, even on first delivery.
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    channel.basic_ack(method.delivery_tag)
    channel.queue_declare(queue=queue_name, passive=True)
    return inserted is not None


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.revoked." + suffix
    queue_name = "synapsia.spike02.revoked.queue." + suffix
    tables = {name: sql.Identifier("spike02_" + name + "_" + suffix)
              for name in ("approval", "slot", "execution", "outbox", "inbox", "work")}
    created = []
    connection = None
    channel = None
    exchange_created = False
    queue_created = False
    with internal_connect() as internal:
        def create(name, statement):
            internal.execute(statement)
            created.append(tables[name])

        try:
            create("approval", sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, consumed boolean NOT NULL, "
                                        "status text NOT NULL)").format(tables["approval"]))
            create("slot", sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, execution_id text)").format(tables["slot"]))
            create("execution", sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, request_key text UNIQUE NOT NULL, "
                                         "fingerprint text NOT NULL, state text NOT NULL)").format(tables["execution"]))
            create("outbox", sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY, execution_id text NOT NULL "
                                      "REFERENCES {}(id))").format(tables["outbox"], tables["execution"]))
            create("inbox", sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY, disposition text NOT NULL)")
                   .format(tables["inbox"]))
            create("work", sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(tables["work"]))
            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, false, 'approved')").format(tables["approval"]))
            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, NULL)").format(tables["slot"]))
            key = "request_" + uuid.uuid4().hex
            internal.execute("BEGIN")
            try:
                result = request(internal, tables, key, "same_parameters")
                expect(result[0], "ACCEPTED", "La demande initiale est admise")
                internal.execute("COMMIT")
            except Exception:
                internal.execute("ROLLBACK")
                raise
            execution_id, event_id = result[1], result[2]

            print("CAS 1 — Révocation après admission", flush=True)
            internal.execute("BEGIN")
            try:
                cancelled = internal.execute(sql.SQL("UPDATE {} SET state = 'cancelled_before_write' "
                                                      "WHERE id = %s AND state = 'queued' RETURNING state")
                                             .format(tables["execution"]), (execution_id,)).fetchone()
                expect(cancelled, ("cancelled_before_write",), "L'exécution est annulée avant écriture")
                internal.execute(sql.SQL("UPDATE {} SET status = 'revoked' WHERE id = 1").format(tables["approval"]))
                internal.execute("COMMIT")
            except Exception:
                internal.execute("ROLLBACK")
                raise
            with internal_connect() as retry:
                retry.execute("BEGIN")
                try:
                    expect(request(retry, tables, key, "same_parameters"),
                           ("REPLAY", execution_id, "cancelled_before_write"),
                           "La demande répétée retrouve l'exécution annulée")
                    expect(request(retry, tables, key, "different_parameters"), ("CONFLICT", None, None),
                           "Les paramètres incompatibles sont refusés")
                    expect(request(retry, tables, "new_" + uuid.uuid4().hex, "same_parameters"), ("DENIED", None, None),
                           "Une nouvelle demande indépendante est refusée")
                    retry.execute("COMMIT")
                except Exception:
                    retry.execute("ROLLBACK")
                    raise
            expect(internal.execute(sql.SQL("SELECT execution_id FROM {} WHERE id = 1").format(tables["slot"])).fetchone(),
                   (execution_id,), "Le créneau expérimental reste réservé")
            expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(tables["execution"])).fetchone(),
                   (1,), "Aucune nouvelle exécution n'est créée")

            print("CAS 2 — Messages tardifs après révocation", flush=True)
            connection = pika.BlockingConnection(parameters("rabbitmq"))
            channel = connection.channel()
            channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
            exchange_created = True
            channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
            queue_created = True
            channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
            channel.confirm_delivery()
            publish(channel, exchange, event_id)
            publish(channel, exchange, event_id)
            expect(handle(channel, queue_name, internal, tables, event_id, execution_id), True,
                   "Le premier message tardif est constaté sans prise en charge")
            expect(handle(channel, queue_name, internal, tables, event_id, execution_id), False,
                   "La répétition est dédupliquée sans prise en charge")
            expect(internal.execute(sql.SQL("SELECT count(*), min(disposition) FROM {}").format(tables["inbox"]))
                   .fetchone(), (1, "cancelled"), "Un seul constat d'annulation est persisté")
            expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(tables["work"]))
                   .fetchone(), (0,), "Aucun travail n'est créé")
            expect(internal.execute(sql.SQL("SELECT state FROM {} WHERE id = %s").format(tables["execution"]),
                                    (execution_id,)).fetchone(), ("cancelled_before_write",),
                   "L'exécution reste annulée")
            print("Révocation expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
        finally:
            if channel is not None and channel.is_open:
                if queue_created:
                    channel.queue_delete(queue=queue_name)
                if exchange_created:
                    channel.exchange_delete(exchange=exchange)
            if connection is not None and connection.is_open:
                connection.close()
            for table in reversed(created):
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
