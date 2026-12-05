#!/usr/bin/env python3
"""Synthetic threshold discovered after confirmed or uncertain target commit."""

import secrets
import sys
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy, connect as writer_connect
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike03_pg_collation import target_connect
from spike03_pg_existing import apply_row, source_row


def scenario(internal, execution, rejects, target, admin, observer, password, lock_key, lost):
    print("CAS — " + ("confirmation cible perdue" if lost else "commit cible confirmé"), flush=True)
    admin.execute(sql.SQL("TRUNCATE {}").format(target))
    internal.execute(sql.SQL("TRUNCATE {}, {}").format(execution, rejects))
    internal.execute(sql.SQL("INSERT INTO {} VALUES (1, 1, 1, 'pending_resolution', false, NULL)")
                     .format(execution))
    internal.execute(sql.SQL("INSERT INTO {} VALUES (2)").format(rejects))
    region, code, _, date = source_row(5)
    admin.execute(sql.SQL("INSERT INTO {} VALUES (%s, %s, %s, %s, 'preexisting')").format(target),
                  (region, code, "Autre-valeur", date))
    with writer_connect(password) as prior:
        prior.execute("BEGIN")
        expect(apply_row(prior, target, source_row(8)), "INSERTED", "Le lot précédent prépare son écriture")
        prior.execute("COMMIT")
    expect(observer.execute(sql.SQL("SELECT origin FROM {} WHERE code = 8").format(target)).fetchone(),
           ("test-insert",), "Le lot précédent confirmé est visible")
    proxy = Proxy() if lost else None
    writer = None
    try:
        writer = writer_connect(password, proxy.port, "127.0.0.1") if lost else writer_connect(password)
        writer.execute("SET statement_timeout = '15s'")
        writer.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
        writer.execute("BEGIN")
        expect(apply_row(writer, target, source_row(1)), "INSERTED", "Le lot courant prépare une insertion")
        expect(observer.execute(sql.SQL("SELECT count(*) FROM {} WHERE code = 1").format(target)).fetchone()[0], 0,
               "L'insertion non validée reste invisible")
        if lost:
            proxy.intercept_commit.set()
            try:
                writer.execute("COMMIT")
            except psycopg.Error:
                print("OK La confirmation du commit cible n'est pas reçue", flush=True)
            else:
                raise RuntimeError("confirmation de commit inattendue")
            expect(proxy.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT cible est interceptée")
        else:
            writer.execute("COMMIT")
            print("OK Le commit cible est confirmé au worker", flush=True)
        writer.close()
        gate = internal.execute(sql.SQL("UPDATE {} SET status = 'running' WHERE id = 1 AND status = 'running' RETURNING id")
                                .format(execution)).fetchone()
        expect(gate, None, "Aucun lot suivant ne démarre avant résolution et contrôle")
        with writer_connect(password) as recovery:
            recovery.execute("SET statement_timeout = '15s'")
            recovery.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
            try:
                region, code, payload, expected_date = source_row(1)
                observed = recovery.execute(sql.SQL("SELECT payload, value_date::text FROM {} WHERE region = %s AND code = %s")
                                            .format(target), (region, code)).fetchone()
                expect(observed, (payload, expected_date), "La ligne du lot courant est présente et conforme")
                disposition = "present_conforme_origine_incertaine" if lost else "inserted_confirmed"
                print("OK Disposition prudente : " + disposition, flush=True)
                # The test deliberately delays this read to model late discovery;
                # it does not prescribe skipping the normal pre-commit checks.
                region, code, payload, expected_date = source_row(5)
                conflict = recovery.execute(sql.SQL("SELECT payload, value_date::text FROM {} WHERE region = %s AND code = %s")
                                            .format(target), (region, code)).fetchone()
                expect(conflict, ("Autre-valeur", expected_date), "Une divergence est constatée après le commit")
                expect(conflict != (payload, expected_date), True, "Cette divergence constitue un rejet distinct")
                internal.execute("BEGIN")
                internal.execute(sql.SQL("INSERT INTO {} VALUES (5) ON CONFLICT DO NOTHING").format(rejects))
                distinct = internal.execute(sql.SQL("SELECT count(*) FROM {}").format(rejects)).fetchone()[0]
                expect(distinct, 2, "Deux rejets distincts dépassent le seuil de 1")
                result = internal.execute(sql.SQL("UPDATE {} SET reject_count = %s, status = 'threshold_stopped', "
                                                  "checkpoint = true, disposition = %s WHERE id = 1 AND checkpoint = false "
                                                  "RETURNING reject_count, status, checkpoint, disposition").format(execution),
                                          (distinct, disposition)).fetchone()
                expect(result, (2, "threshold_stopped", True, disposition), "Arrêt et disposition sont préparés ensemble")
                internal.execute("COMMIT")
                internal.execute("BEGIN")
                internal.execute(sql.SQL("INSERT INTO {} VALUES (5) ON CONFLICT DO NOTHING").format(rejects))
                repeated = internal.execute(sql.SQL("UPDATE {} SET reject_count = %s WHERE id = 1 AND checkpoint = false RETURNING id")
                                            .format(execution), (distinct,)).fetchone()
                expect(repeated, None, "La répétition ne réapplique pas le bilan")
                internal.execute("COMMIT")
                expect(internal.execute(sql.SQL("SELECT count(*) FROM {}").format(rejects)).fetchone()[0], 2,
                       "La répétition conserve deux rejets distincts")
                expect(internal.execute(sql.SQL("SELECT reject_count, status, checkpoint, disposition FROM {} WHERE id = 1")
                                        .format(execution)).fetchone(), (2, "threshold_stopped", True, disposition),
                       "Le bilan final reste inchangé")
                gate = internal.execute(sql.SQL("UPDATE {} SET status = 'running' WHERE id = 1 AND status = 'running' RETURNING id")
                                        .format(execution)).fetchone()
                expect(gate, None, "Le lot suivant reste refusé")
                actual = observer.execute(sql.SQL("SELECT code, payload, origin FROM {} ORDER BY code").format(target)).fetchall()
                expected = [(1, source_row(1)[2], "test-insert"), (5, "Autre-valeur", "preexisting"),
                            (8, source_row(8)[2], "test-insert")]
                expect(actual, expected, "Les écritures déjà validées et la ligne divergente sont conservées")
            finally:
                recovery.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
    finally:
        if writer is not None:
            writer.close()
        if proxy is not None:
            proxy.close()


def main():
    suffix = uuid.uuid4().hex
    target = sql.Identifier("spike03_post_target_" + suffix)
    execution = sql.Identifier("spike03_post_execution_" + suffix)
    rejects = sql.Identifier("spike03_post_rejects_" + suffix)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    lock_key = secrets.randbelow(2**62) + 1
    with internal_connect() as internal, target_connect() as admin, target_connect() as observer:
        internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, threshold integer NOT NULL, reject_count integer NOT NULL, "
                                 "status text NOT NULL, checkpoint boolean NOT NULL, disposition text)").format(execution))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY)").format(rejects))
            try:
                admin.execute(sql.SQL('CREATE TABLE {} (region text COLLATE "C" NOT NULL, code bigint NOT NULL, '
                                      'payload text COLLATE "C" NOT NULL, value_date date NOT NULL, origin text NOT NULL, '
                                      'PRIMARY KEY (region, code))').format(target))
                try:
                    admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO synapsia_writer").format(target))
                    scenario(internal, execution, rejects, target, admin, observer, password, lock_key, False)
                    scenario(internal, execution, rejects, target, admin, observer, password, lock_key, True)
                finally:
                    admin.execute(sql.SQL("DROP TABLE {}").format(target))
            finally:
                internal.execute(sql.SQL("DROP TABLE {}").format(rejects))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(execution))
    print("Seuil après commit expérimental ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
