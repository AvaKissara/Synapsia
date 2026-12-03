#!/usr/bin/env python3
"""Admission, lost confirm, duplicate delivery, crash after ack and recovery."""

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
from spike02_ack_recovery import await_worker, recovery_statement
from spike02_confirm_loss import await_relay, consume, parameters, publish
from spike02_transactional_outbox import admission_with_outbox, snapshot


def terminate(process):
    if process.poll() is None:
        process.kill()
        process.wait(timeout=10)


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.integrated." + suffix
    queue_name = "synapsia.spike02.integrated.queue." + suffix
    names = {name: "spike02_" + name + "_" + suffix
             for name in ("approval", "slot", "execution", "outbox", "inbox", "work")}
    tables = {name: sql.Identifier(value) for name, value in names.items()}
    created = []
    processes = []
    connection = None
    channel = None
    exchange_created = False
    queue_created = False
    with internal_connect() as internal:
        def create(name, statement):
            internal.execute(statement)
            created.append(tables[name])

        try:
            create("approval", sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, consumed boolean NOT NULL)")
                   .format(tables["approval"]))
            create("slot", sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, execution_id text)")
                   .format(tables["slot"]))
            create("execution", sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, approval_id integer NOT NULL "
                                         "REFERENCES {}(id), request_key text UNIQUE NOT NULL, fingerprint text NOT NULL)")
                   .format(tables["execution"], tables["approval"]))
            create("outbox", sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, execution_id text UNIQUE NOT NULL "
                                      "REFERENCES {}(id), state text NOT NULL)")
                   .format(tables["outbox"], tables["execution"]))
            create("inbox", sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(tables["inbox"]))
            create("work", sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id), "
                                    "state text NOT NULL, generation integer NOT NULL, owner text NOT NULL)")
                   .format(tables["work"], tables["inbox"]))
            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, false)").format(tables["approval"]))
            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, NULL)").format(tables["slot"]))

            print("ÉTAPE 1 — Admission et outbox", flush=True)
            internal.execute("BEGIN")
            try:
                result = admission_with_outbox(internal, tables["approval"], tables["slot"], tables["execution"],
                                               tables["outbox"], "request_" + uuid.uuid4().hex)
                expect(result[0], "ACCEPTED", "L'admission prépare l'exécution et son événement")
                internal.execute("COMMIT")
            except Exception:
                internal.execute("ROLLBACK")
                raise
            execution_id, event_id = result[1], result[2]
            expect(snapshot(internal, tables["approval"], tables["slot"], tables["execution"], tables["outbox"]),
                   (True, execution_id, 1, 1), "Admission, créneau et événement sont persistés")

            connection = pika.BlockingConnection(parameters("rabbitmq"))
            channel = connection.channel()
            channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
            exchange_created = True
            channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
            queue_created = True
            channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
            channel.confirm_delivery()

            print("ÉTAPE 2 — Confirmation perdue et republication", flush=True)
            relay_script = Path(__file__).with_name("spike02_confirm_loss.py")
            relay = subprocess.Popen([sys.executable, str(relay_script), "--relay", exchange, event_id],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
            processes.append(relay)
            await_relay(relay)
            terminate(relay)
            expect(internal.execute(sql.SQL("SELECT state FROM {} WHERE id = %s").format(tables["outbox"]),
                                    (event_id,)).fetchone(), ("pending",), "L'événement reste en attente")
            publish(channel, exchange, event_id)
            expect(internal.execute(sql.SQL("UPDATE {} SET state = 'published' WHERE id = %s AND state = 'pending' "
                                            "RETURNING state").format(tables["outbox"]), (event_id,)).fetchone(),
                   ("published",), "La republication confirmée est enregistrée")

            print("ÉTAPE 3 — Prise en charge, acquittement et crash", flush=True)
            worker_script = Path(__file__).with_name("spike02_ack_recovery.py")
            worker = subprocess.Popen([sys.executable, str(worker_script), "--worker", queue_name, event_id,
                                       names["inbox"], names["work"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, bufsize=1)
            processes.append(worker)
            await_worker(worker)
            terminate(worker)
            print("OK Fin du processus worker confirmée après acquittement", flush=True)
            expect(consume(channel, queue_name, event_id, internal, tables["inbox"], tables["work"]), False,
                   "La seconde livraison est dédupliquée après prise en charge")
            channel.queue_declare(queue=queue_name, passive=True)
            method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
            if method is not None:
                channel.basic_nack(method.delivery_tag, requeue=True)
                raise RuntimeError("Unexpected message after duplicate acknowledgement")
            print("OK Aucune nouvelle livraison disponible", flush=True)

            print("ÉTAPE 4 — Récupération depuis l'état durable", flush=True)
            # Only the explicitly confirmed death of this synthetic worker
            # permits this simplified transition; target fencing is out of scope.
            expect(internal.execute(recovery_statement(tables["work"]), (event_id,)).fetchone(),
                   ("recovering", 2), "Le travail est retrouvé et placé en reprise")
            expect(internal.execute(recovery_statement(tables["work"]), (event_id,)).fetchone(), None,
                   "Une inspection répétée ne reprend pas une seconde fois le travail")
            expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(tables["inbox"])).fetchone(), (1,),
                   "Un seul identifiant inbox est persisté")
            expect(internal.execute(sql.SQL("SELECT count(*), min(state), min(generation) FROM {}").format(tables["work"]))
                   .fetchone(), (1, "recovering", 2), "Une seule prise en charge est en reprise")
            expect(internal.execute(sql.SQL("SELECT state FROM {} WHERE id = %s").format(tables["outbox"]),
                                    (event_id,)).fetchone(), ("published",), "L'événement d'origine reste suivi")
            print("Parcours intégré expérimental ; SPIKE-02 reste non qualifié.", flush=True)
        finally:
            for process in processes:
                terminate(process)
                process.stdin.close()
                process.stdout.close()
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
