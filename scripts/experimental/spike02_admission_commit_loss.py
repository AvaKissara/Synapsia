#!/usr/bin/env python3
"""Retry transactional admission after a dropped PostgreSQL COMMIT response."""

import sys
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike01_commit_disconnect import Proxy
from spike02_transactional_outbox import admission_with_outbox, snapshot


def case(control, approvals, slots, executions, outbox, after_commit):
    password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
    request_key = "request_" + uuid.uuid4().hex
    proxy = Proxy(host="postgres-internal")
    client = None
    try:
        client = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                 user="synapsia_admin", password=password, sslmode="disable",
                                 connect_timeout=10, autocommit=True, cursor_factory=psycopg.ClientCursor)
        client.execute("BEGIN")
        initial = admission_with_outbox(client, approvals, slots, executions, outbox, request_key)
        expect(initial[0], "ACCEPTED", "L'admission et l'événement sont préparés")
        expect(snapshot(control, approvals, slots, executions, outbox), (False, None, 0, 0),
               "Les changements non validés sont invisibles")
        if after_commit:
            proxy.intercept_commit.set()
        else:
            proxy.close()
            print("OK Canal fermé avant l'envoi du commit", flush=True)
        try:
            client.execute("COMMIT")
        except psycopg.Error:
            print("OK Le demandeur ne reçoit aucune confirmation du commit", flush=True)
        else:
            raise RuntimeError("The client unexpectedly received the commit confirmation")
        if after_commit:
            expect(proxy.commit_response_seen.wait(timeout=10), True,
                   "La réponse COMMIT de PostgreSQL a été interceptée")
        client.close()
        # A fresh transaction repeats the exact request. It serializes on the
        # slot and therefore waits for an abandoned transaction to end.
        with internal_connect() as retry:
            retry.execute("SET statement_timeout = '10s'")
            retry.execute("BEGIN")
            result = admission_with_outbox(retry, approvals, slots, executions, outbox, request_key)
            if after_commit:
                expect(result, ("REPLAY", initial[1], initial[2]),
                       "La répétition retrouve la même exécution et le même événement")
            else:
                expect(result[0], "ACCEPTED", "La répétition est admise après annulation du premier essai")
                if result[1:] == initial[1:]:
                    raise RuntimeError("Rolled-back identifiers unexpectedly reused")
            retry.execute("COMMIT")
        expect(snapshot(control, approvals, slots, executions, outbox), (True, result[1], 1, 1),
               "Une seule admission et un seul événement sont persistés")
        expect(control.execute(sql.SQL("SELECT state FROM {} WHERE id = %s").format(outbox),
                               (result[2],)).fetchone(), ("pending",), "L'événement reste en attente")
    finally:
        if client is not None:
            client.close()
        proxy.close()


def reset(control, approvals, slots, executions, outbox):
    control.execute(sql.SQL("DELETE FROM {}").format(outbox))
    control.execute(sql.SQL("UPDATE {} SET execution_id = NULL WHERE id = 1").format(slots))
    control.execute(sql.SQL("DELETE FROM {}").format(executions))
    control.execute(sql.SQL("UPDATE {} SET consumed = false WHERE id = 1").format(approvals))


def main():
    suffix = uuid.uuid4().hex
    approvals = sql.Identifier("spike02_approval_" + suffix)
    slots = sql.Identifier("spike02_slot_" + suffix)
    executions = sql.Identifier("spike02_execution_" + suffix)
    outbox = sql.Identifier("spike02_outbox_" + suffix)
    with internal_connect() as control:
        control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, consumed boolean NOT NULL)").format(approvals))
        try:
            control.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, execution_id text)").format(slots))
            try:
                control.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, approval_id integer NOT NULL REFERENCES {}(id), "
                                        "request_key text UNIQUE NOT NULL, fingerprint text NOT NULL)")
                                .format(executions, approvals))
                try:
                    control.execute(sql.SQL("CREATE TABLE {} (id text PRIMARY KEY, execution_id text UNIQUE NOT NULL "
                                            "REFERENCES {}(id), state text NOT NULL)").format(outbox, executions))
                    try:
                        control.execute(sql.SQL("INSERT INTO {} VALUES (1, false)").format(approvals))
                        control.execute(sql.SQL("INSERT INTO {} VALUES (1, NULL)").format(slots))
                        print("CAS 1 — Coupure avant commit de l'admission", flush=True)
                        case(control, approvals, slots, executions, outbox, after_commit=False)
                        reset(control, approvals, slots, executions, outbox)
                        print("CAS 2 — Réponse du commit d'admission perdue", flush=True)
                        case(control, approvals, slots, executions, outbox, after_commit=True)
                        print("Admission expérimentale ; SPIKE-02 reste non qualifié.", flush=True)
                    finally:
                        control.execute(sql.SQL("DROP TABLE {}").format(outbox))
                finally:
                    control.execute(sql.SQL("DROP TABLE {}").format(executions))
            finally:
                control.execute(sql.SQL("DROP TABLE {}").format(slots))
        finally:
            control.execute(sql.SQL("DROP TABLE {}").format(approvals))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
