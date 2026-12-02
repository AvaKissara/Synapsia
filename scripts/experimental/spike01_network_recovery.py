#!/usr/bin/env python3
"""Combine durable intent with two controlled commit-channel failures."""

import secrets
import sys
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy, connect
from spike01_sqlalchemy import LOCK_KEY, expect


def internal_connect():
    password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
    return psycopg.connect(host="postgres-internal", dbname="synapsia_internal",
                           user="synapsia_admin", password=password, sslmode="disable",
                           connect_timeout=10, autocommit=True)


def case(internal, table, password, after_commit):
    row_id = secrets.randbelow(2**62) + 1
    name = "spike01_recovery_" + uuid.uuid4().hex
    statement = sql.SQL("INSERT INTO {} (id, expected, checkpoint) VALUES (%s, %s, NULL)").format(table)
    internal.execute(statement, (row_id, name))
    lookup = sql.SQL("SELECT expected, checkpoint FROM {} WHERE id = %s").format(table)
    expect(internal.execute(lookup, (row_id,)).fetchone(), (name, None),
           "L'intention est durable avant écriture ; aucun checkpoint")
    proxy = Proxy()
    worker = None
    try:
        worker = connect(password, proxy.port, "127.0.0.1")
        expect(worker.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0], True,
               "Le worker détient le verrou cible")
        worker.execute("BEGIN")
        worker.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                       (row_id, name))
        if after_commit:
            proxy.intercept_commit.set()
        else:
            proxy.close()
            print("OK Canal fermé avant l'envoi du commit", flush=True)
        try:
            worker.execute("COMMIT")
        except psycopg.Error:
            print("OK Le worker n'a reçu aucune confirmation de commit", flush=True)
        else:
            raise RuntimeError("Le worker a reçu une confirmation inattendue")
        if after_commit:
            expect(proxy.commit_response_seen.wait(timeout=10), True,
                   "La réponse COMMIT de PostgreSQL a été interceptée")
        worker.close()
        expect(internal.execute(lookup, (row_id,)).fetchone(), (name, None),
               "L'intention subsiste et aucun checkpoint n'a été enregistré")
        with connect(password) as recovery:
            recovery.execute("SET statement_timeout = '10s'")
            recovery.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
            try:
                with connect(password) as control:
                    result = control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                             (row_id,)).fetchone()
                if after_commit:
                    expect(result, (name,), "La ligne cible est présente et conforme")
                    disposition = "conforme_origine_incertaine"
                else:
                    expect(result, None, "La ligne cible est absente")
                    disposition = "absente_sans_reinsertion"
                update = sql.SQL("UPDATE {} SET checkpoint = %s WHERE id = %s AND checkpoint IS NULL "
                                 "RETURNING checkpoint").format(table)
                expect(internal.execute(update, (disposition, row_id)).fetchone(), (disposition,),
                       "La disposition de résolution est enregistrée")
                with connect(password) as control:
                    count = control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                            (row_id,)).fetchone()[0]
                expect(count, 1 if after_commit else 0, "Aucune insertion supplémentaire n'a été effectuée")
            finally:
                recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        print(f"Identifiant synthétique : {row_id}", flush=True)
    finally:
        if worker is not None:
            worker.close()
        proxy.close()


def main():
    writer_password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    table = sql.Identifier("spike01_recovery_" + uuid.uuid4().hex)
    with internal_connect() as internal:
        internal.execute(sql.SQL("CREATE TABLE {} (id bigint PRIMARY KEY, expected text NOT NULL, checkpoint text)")
                         .format(table))
        try:
            print("CAS 1 — Coupure avant commit, ligne absente", flush=True)
            case(internal, table, writer_password, after_commit=False)
            print("CAS 2 — Réponse de commit perdue, ligne conforme", flush=True)
            case(internal, table, writer_password, after_commit=True)
            print("Résolution expérimentale ; SPIKE-01 reste non qualifié.", flush=True)
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(table))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
