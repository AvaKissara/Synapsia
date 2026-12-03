#!/usr/bin/env python3
"""Recover a committed claim after a redelivery is deduplicated and acknowledged."""

import logging
import queue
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
from spike02_confirm_loss import parameters, publish
from spike02_unacked_redelivery import claim_or_replay, receive_redelivery


def replay_worker(queue_name, event_id, inbox_name, work_name):
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    with internal_connect() as internal:
        connection = pika.BlockingConnection(parameters("rabbitmq"))
        try:
            channel = connection.channel()
            method = receive_redelivery(channel, queue_name, event_id)
            expect(claim_or_replay(internal, inbox, work, event_id), False,
                   "La redélivrance retrouve la prise en charge initiale")
            channel.basic_ack(method.delivery_tag)
            # The RPC reply is ordered after the acknowledgement on this channel.
            channel.queue_declare(queue=queue_name, passive=True)
            print("REDELIVERY_ACK_PROCESSED", flush=True)
            sys.stdin.readline()
            raise RuntimeError("Replay worker was not interrupted at the barrier")
        finally:
            if connection.is_open:
                connection.close()


def wait_marker(process, marker):
    lines = queue.Queue()

    def read():
        for line in process.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    while True:
        try:
            line = lines.get(timeout=30)
        except queue.Empty as exc:
            raise RuntimeError("Worker did not reach the expected barrier") from exc
        if line is None:
            raise RuntimeError("Worker exited before the expected barrier")
        if line.startswith("ÉCHEC / NON CONCLUANT"):
            raise RuntimeError(line)
        if line == marker:
            print("OK " + marker, flush=True)
            return
        print("Worker:", line, flush=True)


def stop(process):
    if process.poll() is None:
        process.kill()
        process.wait(timeout=10)


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.redelivery_recovery." + suffix
    queue_name = "synapsia.spike02.redelivery_recovery.queue." + suffix
    inbox_name, work_name = "spike02_inbox_" + suffix, "spike02_work_" + suffix
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    event_id = uuid.uuid4().hex
    connection = None
    channel = None
    processes = []
    exchange_created = False
    queue_created = False
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(inbox))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id), "
                                    "state text NOT NULL, owner text NOT NULL DEFAULT 'worker_a', "
                                    "generation integer NOT NULL DEFAULT 1)").format(work, inbox))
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

                print("CAS 1 — Prise en charge validée puis redélivrée", flush=True)
                original_script = Path(__file__).with_name("spike02_unacked_redelivery.py")
                original = subprocess.Popen([sys.executable, str(original_script), "--worker", queue_name, event_id,
                                             inbox_name, work_name, "after"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, text=True, bufsize=1)
                processes.append(original)
                wait_marker(original, "READY_COMMITTED")
                expect(control.execute(sql.SQL("SELECT state, owner, generation FROM {} WHERE event_id = %s")
                                       .format(work), (event_id,)).fetchone(), ("claimed", "worker_a", 1),
                       "La prise en charge initiale est persistée")
                stop(original)
                print("OK Premier worker interrompu avant acquittement", flush=True)
                replay = subprocess.Popen([sys.executable, __file__, "--replay", queue_name, event_id,
                                           inbox_name, work_name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True, bufsize=1)
                processes.append(replay)
                wait_marker(replay, "REDELIVERY_ACK_PROCESSED")
                stop(replay)
                print("OK Second consommateur interrompu après acquittement", flush=True)
                method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
                if method is not None:
                    channel.basic_nack(method.delivery_tag, requeue=True)
                    raise RuntimeError("Unexpected message after redelivery ack")
                print("OK Aucune nouvelle livraison disponible", flush=True)

                print("CAS 2 — Récupération du travail depuis PostgreSQL", flush=True)
                # The test has explicitly confirmed both process deaths; it does
                # not transfer authority solely on a missing heartbeat.
                recover = sql.SQL("UPDATE {} SET state = 'recovering', owner = 'recovery', generation = 2 "
                                  "WHERE event_id = %s AND state = 'claimed' AND owner = 'worker_a' "
                                  "AND generation = 1 RETURNING state, generation").format(work)
                expect(control.execute(recover, (event_id,)).fetchone(), ("recovering", 2),
                       "Le travail initial est retrouvé et repris avec une nouvelle génération")
                expect(control.execute(recover, (event_id,)).fetchone(), None,
                       "Une inspection répétée ne reprend pas une seconde fois le travail")
                expect(control.execute(sql.SQL("SELECT count(*) FROM {}").format(inbox)).fetchone(), (1,),
                       "Un seul identifiant inbox est persisté")
                expect(control.execute(sql.SQL("SELECT count(*), min(state), min(generation) FROM {}").format(work))
                       .fetchone(), (1, "recovering", 2), "Une seule prise en charge est en reprise")
                print("Récupération expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
            finally:
                for process in processes:
                    stop(process)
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
        if len(sys.argv) == 6 and sys.argv[1] == "--replay":
            replay_worker(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
