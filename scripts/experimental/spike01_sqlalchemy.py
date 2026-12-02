#!/usr/bin/env python3
"""SQLAlchemy/Psycopg experiments on the isolated target fixture."""

import sys
from pathlib import Path

import psycopg
import sqlalchemy
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool


LOCK_KEY = 731490001


def engine_for(user, secret):
    password = Path("/run/secrets", secret).read_text(encoding="utf-8").strip()
    url = URL.create("postgresql+psycopg", username=user, password=password,
                     host="postgres-target", database="synapsia_target")
    return create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 10})


def expect(actual, expected, message):
    if actual != expected:
        raise RuntimeError(f"{message} : attendu {expected!r}, obtenu {actual!r}")
    print("OK", message, flush=True)


def lock(connection):
    return connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}).scalar_one()


def unlock(connection):
    return connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY}).scalar_one()


def main():
    print(f"SQLAlchemy {sqlalchemy.__version__} ; Psycopg {psycopg.__version__}", flush=True)
    writer = engine_for("synapsia_writer", "target_writer_password")
    admin = engine_for("target_admin", "target_admin_password")
    try:
        print("CAS 1 — Fermeture avec NullPool", flush=True)
        with writer.connect() as owner, writer.connect() as contender:
            old_pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
            expect(lock(owner), True, "La connexion dédiée prend le verrou")
            owner.commit()
            expect(lock(contender), False, "La seconde connexion est exclue après commit")
            owner.close()
            expect(lock(contender), True, "La fermeture physique libère le verrou")
            expect(unlock(contender), True, "La seconde connexion libère le verrou")
        with writer.connect() as fresh:
            new_pid = fresh.execute(text("SELECT pg_backend_pid()")).scalar_one()
            if old_pid == new_pid:
                raise RuntimeError("La nouvelle connexion a réutilisé le PID observé précédemment")
            print("OK NullPool ouvre une nouvelle session PostgreSQL", flush=True)

        print("CAS 2 — Perte de la session cible", flush=True)
        with writer.connect() as owner, writer.connect() as contender, admin.connect() as administrator:
            pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
            expect(lock(owner), True, "La connexion cible prend le verrou")
            expect(lock(contender), False, "La seconde connexion est exclue")
            expect(administrator.execute(text("SELECT pg_terminate_backend(:pid, 5000)"),
                                         {"pid": pid}).scalar_one(), True,
                   "L'administrateur termine la session synthétique")
            expect(administrator.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"),
                                         {"pid": pid}).scalar_one(), 0, "La fin de session est confirmée")
            try:
                owner.execute(text("SELECT 1"))
            except DBAPIError as exc:
                expect(exc.connection_invalidated, True, "SQLAlchemy invalide la connexion perdue")
            else:
                raise RuntimeError("La connexion perdue a accepté une commande")
            expect(owner.invalidated, True, "La connexion reste signalée invalide avant toute reconnexion")
            expect(lock(contender), True, "La seconde connexion peut prendre le verrou après perte")
            expect(unlock(contender), True, "La seconde connexion libère le verrou")
        print("Aucune écriture métier exécutée ; SPIKE-01 reste non qualifié.")
    finally:
        writer.dispose()
        admin.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Do not print connection URLs or secrets from driver exceptions.
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
