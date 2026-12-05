#!/usr/bin/env python3
"""Synthetic non-destructive comparison of existing composite PostgreSQL keys."""

import sys
import uuid
from pathlib import Path

from psycopg import sql

from spike01_commit_disconnect import connect as writer_connect
from spike01_sqlalchemy import expect
from spike03_pg_collation import target_connect


CONFORMING = (1, 201, 401, 601, 801)
CONFLICTING = (2, 202, 402, 602, 802)


def source_row(number):
    return (f"K{number:04d}", number, f"Valeur-{number:04d}", "2026-01-01")


def apply_row(connection, table, row):
    region, code, payload, value_date = row
    stored = connection.execute(sql.SQL("SELECT payload, value_date::text FROM {} WHERE region = %s AND code = %s")
                                .format(table), (region, code)).fetchone()
    if stored is not None:
        return "PRESENT_CONFORME" if stored == (payload, value_date) else "TARGET_CONFLICT"
    connection.execute(sql.SQL("INSERT INTO {} (region, code, payload, value_date, origin) "
                               "VALUES (%s, %s, %s, %s, 'test-insert')").format(table), row)
    return "INSERTED"


def process(connection, table):
    results = {}
    for batch_start in range(1, 1001, 100):
        connection.execute("BEGIN")
        try:
            for number in range(batch_start, batch_start + 100):
                results[number] = apply_row(connection, table, source_row(number))
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
    return results


def expected_rows():
    rows = []
    for number in range(1, 1001):
        region, code, payload, date = source_row(number)
        if number in CONFLICTING:
            payload = "Preexistant-different"
        origin = "preexisting" if number in CONFORMING or number in CONFLICTING else "test-insert"
        rows.append((region, code, payload, date, origin))
    return rows


def main():
    name = "spike03_existing_" + uuid.uuid4().hex
    table = sql.Identifier(name)
    with target_connect() as admin, target_connect() as observer:
        admin.execute(sql.SQL('CREATE TABLE {} (region text COLLATE "C" NOT NULL, code bigint NOT NULL, '
                              'payload text COLLATE "C" NOT NULL, value_date date NOT NULL, origin text NOT NULL, '
                              'PRIMARY KEY (region, code))').format(table))
        try:
            admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO synapsia_writer").format(table))
            initial = []
            for number in CONFORMING + CONFLICTING:
                region, code, payload, date = source_row(number)
                initial.append((region, code, "Preexistant-different" if number in CONFLICTING else payload,
                                date, "preexisting"))
            with admin.cursor() as cursor:
                cursor.executemany(sql.SQL("INSERT INTO {} (region, code, payload, value_date, origin) "
                                           "VALUES (%s, %s, %s, %s, %s)").format(table), initial)
            expect(observer.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0], 10,
                   "Dix lignes préexistantes sont visibles indépendamment")
            password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
            with writer_connect(password) as writer:
                rights = writer.execute("SELECT has_table_privilege(current_user, %s, 'SELECT'), "
                                        "has_table_privilege(current_user, %s, 'INSERT'), "
                                        "has_table_privilege(current_user, %s, 'UPDATE'), "
                                        "has_table_privilege(current_user, %s, 'DELETE')",
                                        (name, name, name, name)).fetchone()
                expect(rights, (True, True, False, False), "Le compte d'essai ne peut ni modifier ni supprimer")
                results = process(writer, table)
                expect([number for number, result in results.items() if result == "PRESENT_CONFORME"], list(CONFORMING),
                       "Cinq clés préexistantes sont reconnues conformes")
                expect([number for number, result in results.items() if result == "TARGET_CONFLICT"], list(CONFLICTING),
                       "Cinq divergences sont classées TARGET_CONFLICT")
                expect(sum(result == "INSERTED" for result in results.values()), 990, "990 lignes absentes sont insérées")
                observed = observer.execute(sql.SQL("SELECT region, code, payload, value_date::text, origin "
                                                    "FROM {} ORDER BY code").format(table)).fetchall()
                expect(observed, expected_rows(), "Les 1 000 valeurs et origines sont vérifiées indépendamment")
                repeat = process(writer, table)
                expect(sum(value == "INSERTED" for value in repeat.values()), 0, "La répétition ne réinsère aucune ligne")
                expect(sum(value == "PRESENT_CONFORME" for value in repeat.values()), 995,
                       "La répétition constate 995 lignes présentes et conformes")
                expect([number for number, result in repeat.items() if result == "TARGET_CONFLICT"], list(CONFLICTING),
                       "Les cinq divergences restent signalées")
                again = observer.execute(sql.SQL("SELECT region, code, payload, value_date::text, origin "
                                                 "FROM {} ORDER BY code").format(table)).fetchall()
                expect(again, observed, "Les lignes préexistantes et les insertions restent inchangées")
        finally:
            admin.execute(sql.SQL("DROP TABLE {}").format(table))
    print("Cible préremplie expérimentale ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
