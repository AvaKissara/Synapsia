#!/usr/bin/env python3
"""Two independent, sequential resolution cases with controlled fixtures."""

import secrets
import subprocess
import sys
import uuid

from spike01_lock import LOCK_KEY, Session, expect
from spike01_stale_authority import internal


def main():
    table = "spike01_resolution_" + uuid.uuid4().hex
    name = "spike01_resolution_" + uuid.uuid4().hex
    base = secrets.randbelow(2**61) * 2 + 1
    sessions = []
    created = False
    try:
        # Two durable intentions; neither one is a proof of a target commit.
        internal(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, expected text NOT NULL, disposition text); "
                 f"INSERT INTO public.{table} VALUES ({base}, '{name}_absent', NULL), "
                 f"({base + 1}, '{name}_expected', NULL);")
        created = True
        recovery = Session()
        sessions.append(recovery)
        fixture = Session()
        sessions.append(fixture)
        control = Session()
        sessions.append(control)
        expect(recovery.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "La résolution détient le verrou cible")
        # Fixture creation is coordinated under this test's already-held lock.
        fixture.execute(f"INSERT INTO public.experimental_clients VALUES ({base + 1}, '{name}_different');")

        print("CAS 1 — Ligne absente après arrêt", flush=True)
        expect(internal(f"SELECT count(*) FROM public.{table} WHERE id = {base} AND disposition IS NULL;"),
               ["1"], "L'intention sans résultat est présente")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {base};"),
               ["0"], "La ligne est absente dans la cible")
        expect(internal(f"UPDATE public.{table} SET disposition = 'absente_apres_arret' WHERE id = {base} "
                        "AND disposition IS NULL RETURNING disposition;"), ["absente_apres_arret"],
               "La résolution constate l'absence sans autoriser la réinsertion")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id = {base};"),
               ["0"], "Aucune écriture n'a eu lieu après l'arrêt simulé")

        print("CAS 2 — Ligne existante divergente", flush=True)
        expected = internal(f"SELECT expected FROM public.{table} WHERE id = {base + 1};")
        actual = control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {base + 1};")
        expect(expected, [name + "_expected"], "La valeur attendue est lue depuis l'intention")
        expect(actual, [name + "_different"], "La valeur cible divergente est observée")
        if actual == expected:
            raise RuntimeError("La fixture n'est pas divergente")
        expect(internal(f"UPDATE public.{table} SET disposition = 'divergente' WHERE id = {base + 1} "
                        "AND disposition IS NULL RETURNING disposition;"), ["divergente"],
               "La divergence est signalée")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {base + 1};"),
               [name + "_different"], "La valeur divergente est conservée sans modification")
        expect(recovery.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "La résolution libère le verrou")
        print(f"Identifiant absent : {base} ; identifiant divergent conservé : {base + 1}")
        print("Deux cas séquentiels simulés ; SPIKE-01 reste non qualifié.")
    finally:
        for session in sessions:
            session.close()
        if created:
            internal(f"DROP TABLE public.{table};")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
