#!/usr/bin/env python3
"""Bounded sequential experiment: stale generation after target reconnection."""

import secrets
import subprocess
import sys
import uuid

from spike01_lock import LOCK_KEY, TIMEOUT_SECONDS, Session, expect


def internal(sql):
    result = subprocess.run(
        ["docker", "compose", "exec", "-T", "postgres-internal", "psql", "-X",
         "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-U", "synapsia_admin",
         "-d", "synapsia_internal", "-c", sql],
        capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def main():
    table = "spike01_authority_" + uuid.uuid4().hex
    name = "spike01_generation_" + uuid.uuid4().hex
    row_id = secrets.randbelow(2**62) + 1
    sessions = []
    created = False
    try:
        internal(f"CREATE TABLE public.{table} (id integer PRIMARY KEY, generation integer NOT NULL); "
                 f"INSERT INTO public.{table} VALUES (1, 1);")
        created = True
        old_generation = internal(f"SELECT generation FROM public.{table} WHERE id = 1;")
        expect(old_generation, ["1"], "L'autorisation initiale est liée à la génération 1")
        a = Session()
        sessions.append(a)
        expect(a.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "A détient le verrou de sa première session")
        a.close()
        sessions.remove(a)
        b = Session()
        sessions.append(b)
        control = Session()
        sessions.append(control)
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "B obtient le verrou après fermeture de la session de A")
        expect(internal(f"UPDATE public.{table} SET generation = 2 WHERE id = 1 RETURNING generation;"),
               ["2"], "La génération d'autorité est avancée à 2")
        reconnected = Session()
        sessions.append(reconnected)
        expect(reconnected.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "La nouvelle session de A ne prend pas le verrou détenu par B")
        expect(b.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "B libère le verrou pour le contrôle de l'ancienne autorisation")
        expect(reconnected.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "A reconnecté obtient le verrou disponible")
        current = internal(f"SELECT generation FROM public.{table} WHERE id = 1;")
        expect(current, ["2"], "La génération courante est lue depuis la base interne")
        if current == old_generation:
            raise RuntimeError("L'ancienne autorisation paraît encore valide")
        print("OK L'autorisation de génération 1 est refusée avant écriture", flush=True)
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {row_id};"),
               ["0"], "La cible ne contient pas la ligne refusée")
        expect(reconnected.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "A reconnecté libère le verrou sans écrire")
        print("Résultat limité au contrôle séquentiel ; SPIKE-01 reste non qualifié.")
    finally:
        for session in sessions:
            session.close()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
