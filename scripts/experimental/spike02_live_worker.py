#!/usr/bin/env python3
"""Do not transfer recovered work while its worker still holds the target lock."""

import logging
import os
import queue
import secrets
import signal
import subprocess
import sys
import threading
import uuid
import warnings
from pathlib import Path

import pika
from psycopg import sql

from spike01_commit_disconnect import connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect
from spike02_confirm_loss import parameters, payload, publish


def worker(queue_name, event_id, inbox_name, work_name, row_id):
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with internal_connect() as internal, connect(password) as target:
        connection = pika.BlockingConnection(parameters("rabbitmq"))
        try:
            channel = connection.channel()
            method, properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
            if method is None or properties is None or properties.message_id != event_id or body != payload(event_id):
                raise RuntimeError("Expected delivery missing or invalid")
            if not target.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
                raise RuntimeError("Target lock unavailable")
            internal.execute("BEGIN")
            try:
                internal.execute(sql.SQL("INSERT INTO {} (event_id) VALUES (%s)").format(inbox), (event_id,))
                internal.execute(sql.SQL("INSERT INTO {} (event_id, state, generation, owner, heartbeat_expired, attempts) "
                                         "VALUES (%s, 'claimed', 1, 'worker_a', false, 1)").format(work), (event_id,))
                internal.execute("COMMIT")
            except Exception:
                internal.execute("ROLLBACK")
                raise
            channel.basic_ack(method.delivery_tag)
            channel.queue_declare(queue=queue_name, passive=True)
            print("CLAIM_ACK_LOCK_HELD", flush=True)
            if sys.stdin.readline().strip() != "FINISH":
                raise RuntimeError("Expected worker completion command")
            authority = internal.execute(sql.SQL("SELECT state, generation, owner FROM {} WHERE event_id = %s")
                                         .format(work), (event_id,)).fetchone()
            if authority != ("claimed", 1, "worker_a"):
                raise RuntimeError("Worker authority is no longer current")
            target.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                           (row_id, "spike02_original"))
            updated = internal.execute(sql.SQL("UPDATE {} SET state = 'done' WHERE event_id = %s "
                                               "AND state = 'claimed' AND generation = 1 AND owner = 'worker_a' "
                                               "RETURNING state").format(work), (event_id,)).fetchone()
            if updated != ("done",):
                raise RuntimeError("Worker completion lost authority")
            target.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            print("WORK_FINISHED", flush=True)
        finally:
            if connection.is_open:
                connection.close()


class Worker:
    def __init__(self, queue_name, event_id, inbox_name, work_name, row_id):
        self.proc = subprocess.Popen([sys.executable, __file__, "--worker", queue_name, event_id,
                                      inbox_name, work_name, str(row_id)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.lines.put(None)

    def wait(self, marker):
        try:
            line = self.lines.get(timeout=30)
        except queue.Empty as exc:
            raise RuntimeError("Worker barrier timed out") from exc
        if line != marker:
            raise RuntimeError(f"Expected {marker}, received {line}")
        print("OK " + marker, flush=True)

    def suspend(self):
        os.kill(self.proc.pid, signal.SIGSTOP)
        _, state = os.waitpid(self.proc.pid, os.WUNTRACED)
        if not os.WIFSTOPPED(state):
            raise RuntimeError("Worker suspension not confirmed")
        print("OK Worker vivant suspendu par le système", flush=True)

    def resume_and_finish(self):
        os.kill(self.proc.pid, signal.SIGCONT)
        self.proc.stdin.write("FINISH\n")
        self.proc.stdin.flush()
        self.wait("WORK_FINISHED")
        if self.proc.wait(timeout=10) != 0:
            raise RuntimeError("Original worker exited unsuccessfully")

    def kill(self):
        if self.proc.poll() is None:
            # SIGKILL also terminates a SIGSTOPped process.
            self.proc.kill()
            self.proc.wait(timeout=10)

    def close(self):
        self.kill()
        self.proc.stdin.close()
        self.proc.stdout.close()


def case(internal, channel, exchange, queue_name, inbox_name, work_name, kill_original):
    event_id = uuid.uuid4().hex
    row_id = secrets.randbelow(2**62) + 1
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    worker_process = None
    publish(channel, exchange, event_id)
    try:
        worker_process = Worker(queue_name, event_id, inbox_name, work_name, row_id)
        worker_process.wait("CLAIM_ACK_LOCK_HELD")
        worker_process.suspend()
        expect(internal.execute(sql.SQL("UPDATE {} SET heartbeat_expired = true WHERE event_id = %s "
                                        "AND state = 'claimed' RETURNING heartbeat_expired").format(work),
                                (event_id,)).fetchone(), (True,), "L'absence de heartbeat est simulée")
        method, _, _ = channel.basic_get(queue=queue_name, auto_ack=False)
        if method is not None:
            channel.basic_nack(method.delivery_tag, requeue=True)
            raise RuntimeError("Unexpected broker message after ack")
        print("OK Aucun message disponible pour déclencher la reprise", flush=True)
        with connect(password) as recovery, connect(password) as control:
            for attempt in (1, 2):
                acquired = recovery.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]
                if acquired:
                    recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
                expect(acquired, False, f"La reprise {attempt} reste bloquée par la session vivante")
            expect(internal.execute(sql.SQL("SELECT state, generation, owner, attempts FROM {} WHERE event_id = %s")
                                    .format(work), (event_id,)).fetchone(), ("claimed", 1, "worker_a", 1),
                   "La suspicion seule ne transfère pas la prise en charge")
            expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                   (row_id,)).fetchone(), (0,), "Aucune écriture cible n'a eu lieu pendant la suspension")
            if not kill_original:
                worker_process.resume_and_finish()
                expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                       (row_id,)).fetchone(), ("spike02_original",),
                       "Le worker initial termine son écriture autorisée")
                expect(internal.execute(sql.SQL("SELECT state, generation, attempts FROM {} WHERE event_id = %s")
                                        .format(work), (event_id,)).fetchone(), ("done", 1, 1),
                       "Le travail terminé n'a pas été repris une seconde fois")
            else:
                worker_process.kill()
                print("OK Fin du processus worker confirmée", flush=True)
                recovery.execute("SET statement_timeout = '10s'")
                recovery.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
                try:
                    expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                           (row_id,)).fetchone(), (0,), "Le lot précédent est constaté absent sous verrou")
                    query = sql.SQL("UPDATE {} SET state = 'recovering', generation = 2, owner = 'recovery', "
                                    "attempts = attempts + 1 WHERE event_id = %s AND state = 'claimed' "
                                    "AND generation = 1 AND owner = 'worker_a' RETURNING generation, attempts").format(work)
                    expect(internal.execute(query, (event_id,)).fetchone(), (2, 2),
                           "Une seule reprise obtient la nouvelle génération")
                    expect(internal.execute(query, (event_id,)).fetchone(), None,
                           "Une demande répétée ne crée pas une autre tentative")
                    recovery.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                                     (row_id, "spike02_recovered"))
                    expect(internal.execute(sql.SQL("UPDATE {} SET state = 'done' WHERE event_id = %s "
                                                   "AND state = 'recovering' AND generation = 2 RETURNING state")
                                            .format(work), (event_id,)).fetchone(), ("done",),
                           "La reprise expérimentale est finalisée")
                    expect(control.execute("SELECT count(*), min(name) FROM public.experimental_clients WHERE client_id = %s",
                                           (row_id,)).fetchone(), (1, "spike02_recovered"),
                           "Une seule écriture de reprise est visible indépendamment")
                finally:
                    recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        expect(internal.execute(sql.SQL("SELECT count(*) FROM {} WHERE event_id = %s").format(inbox),
                                (event_id,)).fetchone(), (1,), "Un seul identifiant inbox est persisté")
        print(f"Identifiant synthétique cible : {row_id}", flush=True)
    finally:
        if worker_process is not None:
            worker_process.close()


def main():
    suffix = uuid.uuid4().hex
    exchange = "synapsia.spike02.live." + suffix
    queue_name = "synapsia.spike02.live.queue." + suffix
    inbox_name, work_name = "spike02_inbox_" + suffix, "spike02_work_" + suffix
    inbox, work = sql.Identifier(inbox_name), sql.Identifier(work_name)
    connection = None
    channel = None
    exchange_created = False
    queue_created = False
    with internal_connect() as internal:
        internal.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY)").format(inbox))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (event_id text PRIMARY KEY REFERENCES {}(event_id), "
                                    "state text NOT NULL, generation integer NOT NULL, owner text NOT NULL, "
                                    "heartbeat_expired boolean NOT NULL, attempts integer NOT NULL)").format(work, inbox))
            try:
                connection = pika.BlockingConnection(parameters("rabbitmq"))
                channel = connection.channel()
                channel.exchange_declare(exchange=exchange, exchange_type="direct", durable=True)
                exchange_created = True
                channel.queue_declare(queue=queue_name, durable=True, exclusive=False, auto_delete=False)
                queue_created = True
                channel.queue_bind(queue=queue_name, exchange=exchange, routing_key="work")
                channel.confirm_delivery()
                print("CAS 1 — Worker suspecté mais vivant", flush=True)
                case(internal, channel, exchange, queue_name, inbox_name, work_name, False)
                print("CAS 2 — Reprise après fin confirmée du worker", flush=True)
                case(internal, channel, exchange, queue_name, inbox_name, work_name, True)
                print("Coordination expérimentale ; SPIKE-01 et SPIKE-02 restent non qualifiés.", flush=True)
            finally:
                if channel is not None and channel.is_open:
                    if queue_created:
                        channel.queue_delete(queue=queue_name)
                    if exchange_created:
                        channel.exchange_delete(exchange=exchange)
                if connection is not None and connection.is_open:
                    connection.close()
                internal.execute(sql.SQL("DROP TABLE {}").format(work))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(inbox))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="__main__")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    try:
        if len(sys.argv) == 7 and sys.argv[1] == "--worker":
            worker(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], int(sys.argv[6]))
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Arguments incorrects")
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
