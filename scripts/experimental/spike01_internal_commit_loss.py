#!/usr/bin/env python3
"""Lose an internal authority-transfer commit response and inspect durable state."""

import sys
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy, connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def case(internal, target_password, internal_password, after_commit):
    table = sql.Identifier("spike01_internal_loss_" + uuid.uuid4().hex)
    internal.execute(sql.SQL("CREATE TABLE {} (generation integer NOT NULL, attempt integer NOT NULL)").format(table))
    proxy = Proxy(host="postgres-internal")
    participant = None
    try:
        internal.execute(sql.SQL("INSERT INTO {} VALUES (1, 1)").format(table))
        participant = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                      user="synapsia_admin", password=internal_password, sslmode="disable",
                                      connect_timeout=10, autocommit=True, cursor_factory=psycopg.ClientCursor)
        participant.execute("BEGIN")
        update = sql.SQL("UPDATE {} SET generation = 2, attempt = 2 WHERE generation = 1 "
                         "RETURNING generation, attempt").format(table)
        expect(participant.execute(update).fetchone(), (2, 2), "Le transfert est préparé dans une transaction")
        query = sql.SQL("SELECT generation, attempt FROM {}").format(table)
        expect(internal.execute(query).fetchone(), (1, 1), "Le transfert non validé est invisible")
        if after_commit:
            proxy.intercept_commit.set()
        else:
            proxy.close()
            print("OK Canal interne fermé avant envoi du commit", flush=True)
        try:
            participant.execute("COMMIT")
        except psycopg.Error:
            print("OK Le participant ne reçoit aucune confirmation du commit", flush=True)
        else:
            raise RuntimeError("Le participant a reçu une confirmation inattendue")
        if after_commit:
            expect(proxy.commit_response_seen.wait(timeout=10), True,
                   "La réponse COMMIT de la base interne est interceptée")
        participant.close()
        # Acquire the target session lock before relying on the latest durable
        # authority state. Do not force old sessions or bypass a blocked lock.
        with connect(target_password) as recovery:
            recovery.execute("SET statement_timeout = '10s'")
            recovery.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
            try:
                # SELECT FOR UPDATE also waits for the abandoned internal
                # transaction to finish before classifying its commit outcome.
                internal.execute("BEGIN")
                try:
                    locked = sql.SQL("SELECT generation, attempt FROM {} FOR UPDATE").format(table)
                    observed = internal.execute(locked).fetchone()
                    expect(observed, (2, 2) if after_commit else (1, 1),
                           "L'état durable est relu après la coupure")
                    next_generation = observed[0] + 1
                    advance = sql.SQL("UPDATE {} SET generation = %s, attempt = %s RETURNING generation").format(table)
                    expect(internal.execute(advance, (next_generation, next_generation)).fetchone(),
                           (next_generation,), "La reprise enregistre une nouvelle génération")
                    internal.execute("COMMIT")
                except Exception:
                    internal.execute("ROLLBACK")
                    raise
                expect(internal.execute(query).fetchone(), (next_generation, next_generation),
                       "La génération de reprise est persistée")
            finally:
                recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    finally:
        if participant is not None:
            participant.close()
        proxy.close()
        internal.execute(sql.SQL("DROP TABLE {}").format(table))


def main():
    target_password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    internal_password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
    with internal_connect() as internal:
        internal.execute("SET statement_timeout = '10s'")
        print("CAS 1 — Coupure avant commit interne", flush=True)
        case(internal, target_password, internal_password, after_commit=False)
        print("CAS 2 — Réponse de commit interne interceptée", flush=True)
        case(internal, target_password, internal_password, after_commit=True)
        print("Aucune écriture cible ; SPIKE-01 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
