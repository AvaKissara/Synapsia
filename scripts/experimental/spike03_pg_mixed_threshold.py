#!/usr/bin/env python3
"""Resolve an uncertain mixed batch before applying a distinct-reject threshold."""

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
from spike03_pg_mixed_batch import EXPECTED, finalize, snapshot


def main():
    suffix = uuid.uuid4().hex
    target = sql.Identifier("spike03_threshold_target_" + suffix)
    batches = sql.Identifier("spike03_threshold_batch_" + suffix)
    lines = sql.Identifier("spike03_threshold_lines_" + suffix)
    execution = sql.Identifier("spike03_threshold_execution_" + suffix)
    rejects = sql.Identifier("spike03_threshold_rejects_" + suffix)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    lock_key = secrets.randbelow(2**62) + 1
    with internal_connect() as internal, target_connect() as admin, target_connect() as observer:
        internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, checkpoint boolean NOT NULL, rejects integer NOT NULL)").format(batches))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY, disposition text NOT NULL, reasons text[] NOT NULL)").format(lines))
            try:
                internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, threshold integer NOT NULL, "
                                         "reject_count integer NOT NULL, status text NOT NULL)").format(execution))
                try:
                    internal.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY)").format(rejects))
                    try:
                        admin.execute(sql.SQL('CREATE TABLE {} (region text COLLATE "C" NOT NULL, code bigint NOT NULL, '
                                              'payload text COLLATE "C" NOT NULL, value_date date NOT NULL, origin text NOT NULL, '
                                              'PRIMARY KEY (region, code))').format(target))
                        try:
                            admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO synapsia_writer").format(target))
                            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, false, 0)").format(batches))
                            internal.execute(sql.SQL("INSERT INTO {} VALUES (1, 1, 0, 'running')").format(execution))
                            for number in (1, 2, 5):
                                region, code, payload, date = source_row(number)
                                admin.execute(sql.SQL("INSERT INTO {} VALUES (%s, %s, %s, %s, 'preexisting')").format(target),
                                              (region, code, "Autre-valeur" if number in (2, 5) else payload, date))
                            with writer_connect(password) as prior:
                                prior.execute("BEGIN")
                                expect(apply_row(prior, target, source_row(8)), "INSERTED", "Le lot précédent prépare une insertion")
                                prior.execute("COMMIT")
                            expect(observer.execute(sql.SQL("SELECT origin FROM {} WHERE code = 8").format(target)).fetchone(),
                                   ("test-insert",), "Le commit du lot précédent est confirmé indépendamment")
                            proxy = Proxy()
                            writer = None
                            try:
                                writer = writer_connect(password, proxy.port, "127.0.0.1")
                                writer.execute("SET statement_timeout = '15s'")
                                writer.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
                                expect(snapshot(internal, batches, lines), ((False, 0), []), "Le lot mixte est non finalisé")
                                writer.execute("BEGIN")
                                results = [apply_row(writer, target, source_row(n)) for n in range(1, 5)]
                                expect(results, ["PRESENT_CONFORME", "TARGET_CONFLICT", "INSERTED", "INSERTED"],
                                       "Le lot mixte prépare ses quatre résultats")
                                proxy.intercept_commit.set()
                                try:
                                    writer.execute("COMMIT")
                                except psycopg.Error:
                                    print("OK La confirmation du commit cible du lot mixte est perdue", flush=True)
                                else:
                                    raise RuntimeError("confirmation de commit inattendue")
                                expect(proxy.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT cible est interceptée")
                                writer.close()
                                expect(snapshot(internal, batches, lines), ((False, 0), []), "Le bilan mixte reste non établi")
                                with writer_connect(password) as recovery:
                                    recovery.execute("SET statement_timeout = '15s'")
                                    recovery.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
                                    try:
                                        decisions = []
                                        for number in range(1, 5):
                                            region, code, payload, date = source_row(number)
                                            row = recovery.execute(sql.SQL("SELECT payload, value_date::text FROM {} "
                                                                           "WHERE region = %s AND code = %s").format(target),
                                                                   (region, code)).fetchone()
                                            if row is None:
                                                raise RuntimeError("résultat cible non établi")
                                            if row == (payload, date):
                                                decisions.append((number, "present_conforme_origine_incertaine", []))
                                            else:
                                                decisions.append((number, "rejet_divergence", ["target_conflict", "fixture_rule"]))
                                        expect(decisions, EXPECTED, "La reprise résout les quatre lignes sous verrou")
                                        internal.execute("BEGIN")
                                        expect(finalize(internal, batches, lines, decisions), "FINALIZED", "La résolution mixte est préparée")
                                        internal.execute(sql.SQL("INSERT INTO {} VALUES (2)").format(rejects))
                                        internal.execute(sql.SQL("UPDATE {} SET reject_count = 1 WHERE id = 1").format(execution))
                                        internal.execute("COMMIT")
                                        expect(snapshot(internal, batches, lines), ((True, 1), EXPECTED), "Le bilan mixte est finalisé")
                                        expect(internal.execute(sql.SQL("SELECT reject_count, status FROM {} WHERE id = 1").format(execution))
                                               .fetchone(), (1, "running"), "Un rejet distinct atteint le seuil sans le dépasser")
                                        recovery.execute("BEGIN")
                                        expect(apply_row(recovery, target, source_row(5)), "TARGET_CONFLICT", "Le lot suivant rencontre une divergence")
                                        expect(apply_row(recovery, target, source_row(6)), "INSERTED", "Une insertion du lot déclencheur est préparée")
                                        previous = {row[0] for row in internal.execute(sql.SQL("SELECT line_id FROM {}").format(rejects)).fetchall()}
                                        attempted = [2, 5, 5]
                                        distinct = previous | set(attempted)
                                        expect(len(distinct), 2, "Les répétitions ne produisent que deux rejets distincts")
                                        expect(len(distinct) > 1, True, "Le seuil est dépassé avant commit cible")
                                        recovery.execute("ROLLBACK")
                                        internal.execute("BEGIN")
                                        for number in attempted:
                                            internal.execute(sql.SQL("INSERT INTO {} VALUES (%s) ON CONFLICT DO NOTHING").format(rejects), (number,))
                                        count = internal.execute(sql.SQL("SELECT count(*) FROM {}").format(rejects)).fetchone()[0]
                                        internal.execute(sql.SQL("UPDATE {} SET reject_count = %s, status = 'threshold_stopped' WHERE id = 1")
                                                         .format(execution), (count,))
                                        internal.execute("COMMIT")
                                        expect(internal.execute(sql.SQL("SELECT reject_count, status FROM {} WHERE id = 1").format(execution))
                                               .fetchone(), (2, "threshold_stopped"), "Le cumul et l'arrêt sont persistés")
                                        gate = internal.execute(sql.SQL("UPDATE {} SET status = 'running' WHERE id = 1 "
                                                                         "AND status = 'running' RETURNING id").format(execution)).fetchone()
                                        expect(gate, None, "Un nouveau lot est refusé après dépassement")
                                        observed = observer.execute(sql.SQL("SELECT code, payload, origin FROM {} ORDER BY code").format(target)).fetchall()
                                        expected = [(n, "Autre-valeur" if n in (2, 5) else source_row(n)[2],
                                                     "preexisting" if n in (1, 2, 5) else "test-insert") for n in (1, 2, 3, 4, 5, 8)]
                                        expect(observed, expected, "Lot confirmé et ligne divergente conservés ; lot déclencheur annulé")
                                        expect(snapshot(internal, batches, lines), ((True, 1), EXPECTED),
                                               "Le bilan du lot mixte résolu reste inchangé")
                                    finally:
                                        recovery.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
                            finally:
                                if writer is not None:
                                    writer.close()
                                proxy.close()
                        finally:
                            admin.execute(sql.SQL("DROP TABLE {}").format(target))
                    finally:
                        internal.execute(sql.SQL("DROP TABLE {}").format(rejects))
                finally:
                    internal.execute(sql.SQL("DROP TABLE {}").format(execution))
            finally:
                internal.execute(sql.SQL("DROP TABLE {}").format(lines))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(batches))
    print("Seuil et lot mixte expérimentaux ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
