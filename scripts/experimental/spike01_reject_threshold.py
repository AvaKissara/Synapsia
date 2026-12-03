#!/usr/bin/env python3
"""Synthetic two-batch rejection threshold and target transaction experiment."""

import secrets
import sys
import uuid
from pathlib import Path

from psycopg import sql

from spike01_commit_disconnect import connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def main():
    suffix = uuid.uuid4().hex
    execution = sql.Identifier("spike01_threshold_" + suffix)
    rejects = sql.Identifier("spike01_rejects_" + suffix)
    base = secrets.randbelow(2**61) * 2 + 1
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with internal_connect() as internal, connect(password) as writer, connect(password) as control:
        internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, threshold integer NOT NULL, "
                                 "reject_count integer NOT NULL, status text NOT NULL)").format(execution))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY)").format(rejects))
            try:
                internal.execute(sql.SQL("INSERT INTO {} VALUES (1, 1, 0, 'running')").format(execution))
                expect(writer.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0], True,
                       "Le worker détient le verrou cible")
                print("CAS 1 — Seuil atteint sans dépassement", flush=True)
                writer.execute("BEGIN")
                writer.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                               (base, "spike01_threshold_committed"))
                # The first distinct reject reaches the inclusive threshold.
                first_rejects = {1}
                expect(len(first_rejects) <= 1, True, "Le nombre de rejets reste dans le seuil")
                writer.execute("COMMIT")
                internal.execute("BEGIN")
                internal.execute(sql.SQL("INSERT INTO {} VALUES (1)").format(rejects))
                internal.execute(sql.SQL("UPDATE {} SET reject_count = 1 WHERE id = 1").format(execution))
                internal.execute("COMMIT")
                expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                       (base,)).fetchone(), ("spike01_threshold_committed",),
                       "Le lot précédent est validé et visible")
                expect(internal.execute(sql.SQL("SELECT reject_count, status FROM {} WHERE id = 1").format(execution)).fetchone(),
                       (1, "running"), "Un rejet distinct est compté et l'exécution reste active")

                print("CAS 2 — Dépassement et répétition d'un rejet", flush=True)
                writer.execute("BEGIN")
                writer.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                               (base + 1, "spike01_threshold_rolled_back"))
                previous = {row[0] for row in internal.execute(sql.SQL("SELECT line_id FROM {}").format(rejects)).fetchall()}
                current = {1, 2}  # line 1 is repeated; line 2 is new.
                distinct = previous | current
                expect(len(distinct), 2, "La ligne rejetée répétée n'est comptée qu'une fois")
                expect(len(distinct) > 1, True, "Le seuil est dépassé avant commit cible")
                writer.execute("ROLLBACK")
                internal.execute("BEGIN")
                for line_id in sorted(current):
                    internal.execute(sql.SQL("INSERT INTO {} VALUES (%s) ON CONFLICT (line_id) DO NOTHING").format(rejects),
                                     (line_id,))
                count = internal.execute(sql.SQL("SELECT count(*) FROM {}").format(rejects)).fetchone()[0]
                internal.execute(sql.SQL("UPDATE {} SET reject_count = %s, status = 'threshold_stopped' WHERE id = 1")
                                 .format(execution), (count,))
                internal.execute("COMMIT")
                expect(internal.execute(sql.SQL("SELECT reject_count, status FROM {} WHERE id = 1").format(execution)).fetchone(),
                       (2, "threshold_stopped"), "Le cumul distinct et l'arrêt sont persistés")
                expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                       (base,)).fetchone(), ("spike01_threshold_committed",),
                       "L'écriture du lot précédent est conservée")
                expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                       (base + 1,)).fetchone()[0], 0, "Le lot déclencheur est annulé")
                next_lot = internal.execute(sql.SQL("UPDATE {} SET status = 'running' WHERE id = 1 "
                                                   "AND status = 'running' RETURNING status").format(execution)).fetchone()
                expect(next_lot, None, "Aucun lot suivant n'est engagé après dépassement")
                expect(writer.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,)).fetchone()[0], True,
                       "Le verrou cible est libéré")
                print(f"Identifiant validé : {base} ; identifiant annulé : {base + 1}", flush=True)
                print("Seuil expérimental ; SPIKE-01 reste non qualifié.", flush=True)
            finally:
                internal.execute(sql.SQL("DROP TABLE {}").format(rejects))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(execution))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
