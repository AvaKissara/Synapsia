#!/usr/bin/env python3
"""Observe reconnect and a deliberately minimal session-bound authorization."""

import secrets
import sys
import uuid

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, PendingRollbackError

from spike01_sqlalchemy import engine_for, expect, lock, unlock


def main():
    writer = engine_for("synapsia_writer", "target_writer_password")
    admin = engine_for("target_admin", "target_admin_password")
    row_id = secrets.randbelow(2**62) + 1
    name = "spike01_reconnect_" + uuid.uuid4().hex
    try:
        with writer.connect() as owner, writer.connect() as contender, admin.connect() as administrator:
            old_pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
            expect(lock(owner), True, "La session initiale prend le verrou")
            expect(lock(contender), False, "La connexion concurrente est exclue")
            expect(administrator.execute(text("SELECT pg_terminate_backend(:pid, 5000)"),
                                         {"pid": old_pid}).scalar_one(), True,
                   "L'administrateur termine la session initiale")
            expect(administrator.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"),
                                         {"pid": old_pid}).scalar_one(), 0, "La fin de session est confirmée")
            print("CAS 1 — Reconnexion après invalidation", flush=True)
            try:
                owner.execute(text("SELECT 1"))
            except DBAPIError as exc:
                expect(exc.connection_invalidated, True, "La perte invalide la connexion")
            else:
                raise RuntimeError("La session terminée a accepté une commande")
            try:
                owner.execute(text("SELECT 1"))
            except PendingRollbackError:
                print("OK SQLAlchemy exige la fin de la transaction invalide", flush=True)
            else:
                raise RuntimeError("Une commande a réussi avant la fin de la transaction invalide")
            owner.rollback()
            new_pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
            if old_pid == new_pid:
                raise RuntimeError("La nouvelle connexion a le même PID que la session terminée")
            print("OK Une nouvelle session est ouverte après rollback", flush=True)
            expect(lock(contender), True, "La session concurrente prend le verrou libéré")
            expect(lock(owner), False, "La session reconnectée ne détient pas le verrou de la concurrente")

            print("CAS 2 — Refus expérimental d'une autorisation liée à l'ancienne session", flush=True)
            expect(unlock(contender), True, "La session concurrente libère le verrou")
            expect(lock(owner), True, "La session reconnectée prend le verrou disponible")
            # Toy guard only: a real authority must bind a robust session identity,
            # execution, attempt, generation and batch, and arbitrate atomically.
            authorized_pid = old_pid
            current_pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
            if authorized_pid == current_pid:
                owner.execute(text("INSERT INTO public.experimental_clients (client_id, name) VALUES (:id, :name)"),
                              {"id": row_id, "name": name})
                owner.commit()
                raise RuntimeError("Une autorisation obsolète a permis l'écriture")
            print("OK Le garde expérimental refuse l'ancienne autorisation", flush=True)
            expect(contender.execute(text("SELECT count(*) FROM public.experimental_clients WHERE client_id = :id"),
                                     {"id": row_id}).scalar_one(), 0,
                   "Aucune ligne n'a été écrite avec cette autorisation")
            expect(unlock(owner), True, "La session reconnectée libère le verrou")
        print("Garde simplifié ; SPIKE-01 reste non qualifié.")
    finally:
        writer.dispose()
        admin.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
