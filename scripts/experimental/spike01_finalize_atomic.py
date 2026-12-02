#!/usr/bin/env python3
"""Atomic internal resolution and idempotent retry for a synthetic batch."""

import secrets
import sys
import uuid
from pathlib import Path

from psycopg import sql

from spike01_commit_disconnect import connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def state(connection, batches, dispositions, row_id):
    statement = sql.SQL("SELECT b.checkpoint, count(d.id) FROM {} b LEFT JOIN {} d ON d.id = b.id "
                        "WHERE b.id = %s GROUP BY b.checkpoint").format(batches, dispositions)
    return connection.execute(statement, (row_id,)).fetchone()


def finalize(connection, batches, dispositions, row_id):
    add = sql.SQL("INSERT INTO {} (id, disposition) VALUES (%s, 'conforme_origine_incertaine') "
                  "ON CONFLICT (id) DO NOTHING RETURNING id").format(dispositions)
    inserted = connection.execute(add, (row_id,)).fetchall()
    checkpoint = sql.SQL("UPDATE {} SET checkpoint = true WHERE id = %s AND checkpoint = false "
                         "RETURNING id").format(batches)
    updated = connection.execute(checkpoint, (row_id,)).fetchall()
    return len(inserted), len(updated)


def main():
    suffix = uuid.uuid4().hex
    batches = sql.Identifier("spike01_batches_" + suffix)
    dispositions = sql.Identifier("spike01_dispositions_" + suffix)
    row_id = secrets.randbelow(2**62) + 1
    name = "spike01_finalization_" + uuid.uuid4().hex
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with internal_connect() as setup:
        setup.execute(sql.SQL("CREATE TABLE {} (id bigint PRIMARY KEY, checkpoint boolean NOT NULL)").format(batches))
        try:
            setup.execute(sql.SQL("CREATE TABLE {} (id bigint PRIMARY KEY REFERENCES {}(id), "
                                  "disposition text NOT NULL)").format(dispositions, batches))
            try:
                setup.execute(sql.SQL("INSERT INTO {} VALUES (%s, false)").format(batches), (row_id,))
                with connect(password) as recovery, connect(password) as control:
                    expect(recovery.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0], True,
                           "La résolution détient le verrou cible")
                    recovery.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                                     (row_id, name))
                    expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                           (row_id,)).fetchone(), (name,), "La ligne cible conforme est observée")

                    print("CAS 1 — Interruption avant commit interne", flush=True)
                    interrupted = internal_connect()
                    try:
                        interrupted.execute("BEGIN")
                        expect(finalize(interrupted, batches, dispositions, row_id), (1, 1),
                               "Disposition et checkpoint sont préparés dans une transaction")
                        expect(state(setup, batches, dispositions, row_id), (False, 0),
                               "Les changements non validés restent invisibles")
                    finally:
                        # Closing an open transaction makes PostgreSQL roll it back.
                        interrupted.close()
                    expect(state(setup, batches, dispositions, row_id), (False, 0),
                           "Après fermeture, aucun des deux changements n'est persisté")

                    print("CAS 2 — Finalisation et répétition", flush=True)
                    setup.execute("BEGIN")
                    expect(finalize(setup, batches, dispositions, row_id), (1, 1),
                           "La reprise prépare disposition et checkpoint ensemble")
                    setup.execute("COMMIT")
                    with internal_connect() as independent:
                        expect(state(independent, batches, dispositions, row_id), (True, 1),
                               "La disposition et le checkpoint sont persistés ensemble")
                    setup.execute("BEGIN")
                    expect(finalize(setup, batches, dispositions, row_id), (0, 0),
                           "La répétition ne crée aucun résultat supplémentaire")
                    setup.execute("COMMIT")
                    with internal_connect() as independent:
                        expect(state(independent, batches, dispositions, row_id), (True, 1),
                               "Une seule disposition reste associée à la ligne")
                    expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                           (row_id,)).fetchone(), (name,), "La ligne cible est inchangée")
                    expect(recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,)).fetchone()[0], True,
                           "La résolution libère le verrou cible")
                print(f"Identifiant synthétique conservé : {row_id}")
                print("Finalisation expérimentale ; SPIKE-01 reste non qualifié.")
            finally:
                setup.execute(sql.SQL("DROP TABLE {}").format(dispositions))
        finally:
            setup.execute(sql.SQL("DROP TABLE {}").format(batches))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
