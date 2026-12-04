#!/usr/bin/env python3
"""Compare global composite keys with PostgreSQL C collation using synthetic tables."""

import sys
import tempfile
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_sqlalchemy import expect
from spike03_csv_candidate import read_csv
from spike03_global_batches import GROUPS, REJECTED, ROWS, build_fixture, plan_batches
from spike03_numeric_candidate import analyze_composite


def target_connect():
    password = Path("/run/secrets/target_admin_password").read_text(encoding="utf-8").strip()
    return psycopg.connect(host="postgres-target", dbname="synapsia_target", user="target_admin",
                           password=password, sslmode="disable", connect_timeout=10, autocommit=True)


def main():
    suffix = uuid.uuid4().hex
    keys = sql.Identifier("spike03_keys_" + suffix)
    target = sql.Identifier("spike03_target_" + suffix)
    with tempfile.TemporaryDirectory(prefix="synapsia-spike03-collation-") as temporary:
        path = Path(temporary) / "fixture.csv"
        build_fixture(path)
        parsed = read_csv(path, ",")
        records = parsed["records"]
        analysis = analyze_composite(records)
        expect(len(records), ROWS, "Les 1 205 enregistrements sont lus")
        expect(analysis["duplicate_groups"], GROUPS, "Les groupes attendus sont établis globalement")
        expect(analysis["unique_rejected_logical_numbers"], REJECTED, "Les 13 rejets distincts sont établis avant insertion")
        with target_connect() as control, target_connect() as observer:
            control.execute(sql.SQL('CREATE TABLE {} (ref integer PRIMARY KEY, region text COLLATE "C" NOT NULL, '
                                    'code bigint NOT NULL)').format(keys))
            try:
                control.execute(sql.SQL('CREATE TABLE {} (ref integer UNIQUE NOT NULL, region text COLLATE "C" NOT NULL, '
                                        'code bigint NOT NULL, value_date date NOT NULL, PRIMARY KEY (region, code))')
                                .format(target))
                try:
                    with control.cursor() as cursor:
                        cursor.executemany(sql.SQL("INSERT INTO {} (ref, region, code) VALUES (%s, %s, %s)").format(keys),
                                           [(number, key[0], int(key[1]))
                                            for number, key in analysis["transformed_keys"].items()])
                    rows = observer.execute(sql.SQL("SELECT region, code, array_agg(ref ORDER BY ref) FROM {} "
                                                   "GROUP BY region, code HAVING count(*) > 1 ORDER BY region, code")
                                           .format(keys)).fetchall()
                    expected = [(group["transformed_key"][0], int(group["transformed_key"][1]), group["logical_numbers"])
                                for group in GROUPS]
                    expect(rows, expected, "PostgreSQL retrouve les trois groupes et toutes leurs références")
                    expect(observer.execute('SELECT %s::text COLLATE "C" = %s::text COLLATE "C"',
                                           ("é", "e\u0301")).fetchone()[0], False,
                           "La collation C distingue les deux formes Unicode")
                    expected_refs = [number for number in range(1, ROWS + 1) if number not in REJECTED]
                    expected_rows = [(number, analysis["transformed_keys"][number][0],
                                      int(analysis["transformed_keys"][number][1]), records[number - 1]["values"][2])
                                     for number in expected_refs]
                    for batch_size in (100, 500, 1000):
                        control.execute(sql.SQL("TRUNCATE {}").format(target))
                        batches = plan_batches(records, analysis, batch_size)
                        for batch in batches:
                            values = [(number, analysis["transformed_keys"][number][0],
                                       int(analysis["transformed_keys"][number][1]), records[number - 1]["values"][2])
                                      for number in batch]
                            control.execute("BEGIN")
                            try:
                                with control.cursor() as cursor:
                                    cursor.executemany(sql.SQL("INSERT INTO {} (ref, region, code, value_date) "
                                                               "VALUES (%s, %s, %s, %s)").format(target), values)
                                control.execute("COMMIT")
                            except Exception:
                                control.execute("ROLLBACK")
                                raise
                        observed = observer.execute(sql.SQL("SELECT ref, region, code, value_date::text FROM {} ORDER BY ref")
                                                   .format(target)).fetchall()
                        expect(observed, expected_rows, f"Lots de {batch_size} : 1 192 lignes exactes dans la cible synthétique")
                        expect(observer.execute(sql.SQL("SELECT count(*) FROM {} WHERE ref = ANY(%s)").format(target),
                                               (REJECTED,)).fetchone()[0], 0, "Aucune ligne rejetée n'est insérée")
                        expect(observer.execute(sql.SQL("SELECT count(*) FROM {} WHERE ref IN (5, 6)").format(target))
                               .fetchone()[0], 2, "Les deux clés Unicode distinctes sont présentes")
                    control.execute("BEGIN")
                    try:
                        try:
                            control.execute(sql.SQL("INSERT INTO {} (ref, region, code, value_date) "
                                                    "VALUES (%s, %s, %s, %s)").format(target),
                                            (99999, "é", 2, "2026-01-01"))
                        except psycopg.errors.UniqueViolation:
                            print("OK Une répétition exacte de clé est refusée par PostgreSQL", flush=True)
                        else:
                            raise RuntimeError("répétition exacte de clé acceptée")
                    finally:
                        control.execute("ROLLBACK")
                    expect(observer.execute(sql.SQL("SELECT count(*) FROM {}").format(target)).fetchone()[0], 1192,
                           "La cible reste inchangée après la tentative de doublon")
                finally:
                    control.execute(sql.SQL("DROP TABLE {}").format(target))
            finally:
                control.execute(sql.SQL("DROP TABLE {}").format(keys))
    print("Tables cibles synthétiques supprimées ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
