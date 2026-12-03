#!/usr/bin/env python3
"""Container-side phases for the isolated target-outage experiment."""

import sys
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import LOCK_KEY, expect


def main(phase, table_name, row_id):
    if not table_name.startswith("spike01_outage_") or not table_name[15:].isalnum():
        raise RuntimeError("Invalid fixture table name")
    table = sql.Identifier(table_name)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    with internal_connect() as internal:
        if phase == "unavailable":
            try:
                target = connect(password)
            except psycopg.OperationalError:
                print("OK La cible expérimentale est inaccessible depuis le réseau des conteneurs", flush=True)
            else:
                target.close()
                raise RuntimeError("Target unexpectedly available")
            change = sql.SQL("UPDATE {} SET resolution = 'blocked_unavailable' "
                             "WHERE reserved AND generation = 1 AND resolution = 'pending' RETURNING resolution").format(table)
            expect(internal.execute(change).fetchone(), ("blocked_unavailable",),
                   "Le résultat non établi est enregistré comme bloqué")
            try_next = sql.SQL("UPDATE {} SET generation = 2 WHERE reserved AND generation = 1 "
                               "AND resolution = 'absent' RETURNING generation").format(table)
            for attempt in (1, 2):
                expect(internal.execute(try_next).fetchone(), None,
                       f"La tentative de lot suivant {attempt} est refusée")
            expect(internal.execute(sql.SQL("SELECT reserved, generation, resolution FROM {}").format(table)).fetchone(),
                   (True, 1, "blocked_unavailable"), "Le créneau expérimental reste réservé")
        elif phase == "available":
            expect(internal.execute(sql.SQL("SELECT reserved, generation, resolution FROM {}").format(table)).fetchone(),
                   (True, 1, "blocked_unavailable"), "L'état bloqué a survécu à l'indisponibilité")
            with connect(password) as recovery, connect(password) as control:
                recovery.execute("SET statement_timeout = '10s'")
                recovery.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
                try:
                    expect(control.execute("SELECT count(*) FROM public.experimental_clients WHERE client_id = %s",
                                           (row_id,)).fetchone()[0], 0, "La cible restaurée ne contient pas la ligne")
                    resolve = sql.SQL("UPDATE {} SET resolution = 'absent' WHERE reserved AND generation = 1 "
                                      "AND resolution = 'blocked_unavailable' RETURNING resolution").format(table)
                    expect(internal.execute(resolve).fetchone(), ("absent",), "La résolution est enregistrée")
                    admit = sql.SQL("UPDATE {} SET generation = 2 WHERE reserved AND generation = 1 "
                                    "AND resolution = 'absent' RETURNING generation").format(table)
                    expect(internal.execute(admit).fetchone(), (2,), "Un nouveau lot est engagé après résolution")
                    recovery.execute("INSERT INTO public.experimental_clients (client_id, name) VALUES (%s, %s)",
                                     (row_id, "spike01_target_outage"))
                    expect(control.execute("SELECT name FROM public.experimental_clients WHERE client_id = %s",
                                           (row_id,)).fetchone(), ("spike01_target_outage",),
                           "L'écriture de reprise est visible indépendamment")
                finally:
                    recovery.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        else:
            raise RuntimeError("Invalid phase")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 4:
            raise RuntimeError("Invalid arguments")
        main(sys.argv[1], sys.argv[2], int(sys.argv[3]))
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
