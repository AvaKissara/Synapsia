#!/usr/bin/env python3
"""Interrupt internal threshold-stop finalization before or after COMMIT."""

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


DISPOSITION = "present_conforme_origine_incertaine"


def state(connection, execution, rejects):
    execution_row = connection.execute(sql.SQL("SELECT reject_count, status, checkpoint, disposition, next_started "
                                               "FROM {} WHERE id = 1").format(execution)).fetchone()
    rejected = connection.execute(sql.SQL("SELECT line_id FROM {} ORDER BY line_id").format(rejects)).fetchall()
    return execution_row, rejected


def finalize(connection, execution, rejects):
    locked = connection.execute(sql.SQL("SELECT reject_count, status, checkpoint, disposition FROM {} WHERE id = 1 FOR UPDATE")
                                .format(execution)).fetchone()
    if locked == (2, "threshold_stopped", True, DISPOSITION):
        rows = connection.execute(sql.SQL("SELECT line_id FROM {} ORDER BY line_id").format(rejects)).fetchall()
        if rows != [(2,), (5,)]:
            raise RuntimeError("rejets persistés incompatibles")
        return "REPLAY"
    if locked != (1, "pending_resolution", False, None):
        raise RuntimeError("état initial de résolution incompatible")
    connection.execute(sql.SQL("INSERT INTO {} VALUES (5) ON CONFLICT DO NOTHING").format(rejects))
    if connection.execute(sql.SQL("SELECT count(*) FROM {}").format(rejects)).fetchone()[0] != 2:
        raise RuntimeError("nombre de rejets incorrect")
    connection.execute(sql.SQL("UPDATE {} SET reject_count = 2, status = 'threshold_stopped', checkpoint = true, "
                               "disposition = %s WHERE id = 1").format(execution), (DISPOSITION,))
    return "FINALIZED"


def gate(connection, execution):
    return connection.execute(sql.SQL("UPDATE {} SET next_started = next_started + 1 WHERE id = 1 "
                                      "AND status = 'running' AND checkpoint = true RETURNING id").format(execution)).fetchone()


def scenario(internal, execution, rejects, target, admin, observer, password, lock_key, lost_response):
    print("CAS — " + ("réponse du commit interne perdue" if lost_response else "coupure avant commit interne"), flush=True)
    admin.execute(sql.SQL("TRUNCATE {}").format(target))
    internal.execute(sql.SQL("TRUNCATE {}, {}").format(execution, rejects))
    internal.execute(sql.SQL("INSERT INTO {} VALUES (1, 1, 1, 'pending_resolution', false, NULL, 0)").format(execution))
    internal.execute(sql.SQL("INSERT INTO {} VALUES (2)").format(rejects))
    region, code, _, date = source_row(5)
    admin.execute(sql.SQL("INSERT INTO {} VALUES (%s, %s, %s, %s, 'preexisting')").format(target),
                  (region, code, "Autre-valeur", date))
    with writer_connect(password) as prior:
        prior.execute("BEGIN")
        expect(apply_row(prior, target, source_row(8)), "INSERTED", "Le lot précédent prépare son écriture")
        prior.execute("COMMIT")
    proxy_target = Proxy()
    target_writer = None
    try:
        target_writer = writer_connect(password, proxy_target.port, "127.0.0.1")
        target_writer.execute("SET statement_timeout = '15s'")
        target_writer.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
        target_writer.execute("BEGIN")
        expect(apply_row(target_writer, target, source_row(1)), "INSERTED", "Le lot courant prépare son écriture")
        proxy_target.intercept_commit.set()
        try:
            target_writer.execute("COMMIT")
        except psycopg.Error:
            print("OK La confirmation du commit cible n'est pas reçue", flush=True)
        else:
            raise RuntimeError("confirmation cible inattendue")
        expect(proxy_target.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT cible est interceptée")
        target_writer.close()
        with writer_connect(password) as recovery:
            recovery.execute("SET statement_timeout = '15s'")
            recovery.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
            try:
                expect(observer.execute(sql.SQL("SELECT code, payload, origin FROM {} ORDER BY code").format(target)).fetchall(),
                       [(1, source_row(1)[2], "test-insert"), (5, "Autre-valeur", "preexisting"),
                        (8, source_row(8)[2], "test-insert")], "Les écritures cibles sont constatées indépendamment")
                row = recovery.execute(sql.SQL("SELECT payload, value_date::text FROM {} WHERE region = %s AND code = %s")
                                       .format(target), source_row(1)[:2]).fetchone()
                expect(row, source_row(1)[2:], "La reprise constate la présence conforme sans attribution")
                conflict = recovery.execute(sql.SQL("SELECT payload, value_date::text FROM {} WHERE region = %s AND code = %s")
                                            .format(target), source_row(5)[:2]).fetchone()
                expect(conflict, ("Autre-valeur", source_row(5)[3]), "La divergence tardive est constatée")
                expect(gate(internal, execution), None, "La garde refuse un nouveau lot pendant la résolution")
                proxy_internal = Proxy(host="postgres-internal")
                client = None
                try:
                    internal_password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
                    client = psycopg.connect(host="127.0.0.1", port=proxy_internal.port, dbname="synapsia_internal",
                                             user="synapsia_admin", password=internal_password, sslmode="disable",
                                             connect_timeout=10, autocommit=True, cursor_factory=psycopg.ClientCursor)
                    client.execute("BEGIN")
                    expect(finalize(client, execution, rejects), "FINALIZED", "Arrêt et bilan sont préparés ensemble")
                    expect(state(internal, execution, rejects), ((1, "pending_resolution", False, None, 0), [(2,)]),
                           "L'état préparé reste invisible avant commit")
                    if lost_response:
                        proxy_internal.intercept_commit.set()
                    else:
                        proxy_internal.close()
                        print("OK Canal interne fermé avant envoi du commit", flush=True)
                    try:
                        client.execute("COMMIT")
                    except psycopg.Error:
                        print("OK Aucune confirmation du commit interne n'est reçue", flush=True)
                    else:
                        raise RuntimeError("confirmation interne inattendue")
                    if lost_response:
                        expect(proxy_internal.commit_response_seen.wait(timeout=10), True,
                               "La réponse COMMIT interne est interceptée")
                    client.close()
                    with internal_connect() as retry:
                        retry.execute("SET statement_timeout = '15s'")
                        retry.execute("BEGIN")
                        retry.execute(sql.SQL("SELECT id FROM {} WHERE id = 1 FOR UPDATE").format(execution)).fetchone()
                        expected_state = ((2, "threshold_stopped", True, DISPOSITION, 0), [(2,), (5,)]) if lost_response else \
                                         ((1, "pending_resolution", False, None, 0), [(2,)])
                        expect(state(retry, execution, rejects), expected_state, "La reprise relit l'état après interruption")
                        expect(gate(retry, execution), None, "La garde refuse le lot suivant dans l'état relu")
                        expect(finalize(retry, execution, rejects), "REPLAY" if lost_response else "FINALIZED",
                               "La reprise retrouve ou finalise le bilan selon la frontière de commit")
                        retry.execute("COMMIT")
                    expect(state(internal, execution, rejects), ((2, "threshold_stopped", True, DISPOSITION, 0), [(2,), (5,)]),
                           "Arrêt, bilan et deux rejets distincts sont persistés")
                    with internal_connect() as repeat:
                        repeat.execute("BEGIN")
                        expect(finalize(repeat, execution, rejects), "REPLAY", "Une répétition ne recompte aucun rejet")
                        expect(gate(repeat, execution), None, "Le lot suivant reste refusé après reprise")
                        repeat.execute("COMMIT")
                    expect(observer.execute(sql.SQL("SELECT code, payload, origin FROM {} ORDER BY code").format(target)).fetchall(),
                           [(1, source_row(1)[2], "test-insert"), (5, "Autre-valeur", "preexisting"),
                            (8, source_row(8)[2], "test-insert")], "Les écritures et la divergence restent inchangées")
                    expect(observer.execute(sql.SQL("SELECT count(*) FROM {} WHERE code = 6").format(target)).fetchone()[0], 0,
                           "Aucune écriture du lot suivant n'est visible")
                finally:
                    if client is not None:
                        client.close()
                    proxy_internal.close()
            finally:
                recovery.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
    finally:
        if target_writer is not None:
            target_writer.close()
        proxy_target.close()


def main():
    suffix = uuid.uuid4().hex
    target = sql.Identifier("spike03_stop_target_" + suffix)
    execution = sql.Identifier("spike03_stop_execution_" + suffix)
    rejects = sql.Identifier("spike03_stop_rejects_" + suffix)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    lock_key = secrets.randbelow(2**62) + 1
    with internal_connect() as internal, target_connect() as admin, target_connect() as observer:
        internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, threshold integer NOT NULL, reject_count integer NOT NULL, "
                                 "status text NOT NULL, checkpoint boolean NOT NULL, disposition text, next_started integer NOT NULL)").format(execution))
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
    print("Arrêt après commit incertain expérimental ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
