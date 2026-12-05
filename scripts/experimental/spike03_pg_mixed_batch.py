#!/usr/bin/env python3
"""Resolve a synthetic mixed batch after loss of target COMMIT confirmation."""

import secrets
import sys
import threading
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from spike01_commit_disconnect import Proxy, connect as writer_connect
from spike01_batch_finalization import wait_blocked
from spike01_network_recovery import internal_connect
from spike01_sqlalchemy import expect
from spike03_pg_collation import target_connect
from spike03_pg_existing import apply_row, source_row


EXPECTED = [(1, "present_conforme_origine_incertaine", []),
            (2, "rejet_divergence", ["target_conflict", "fixture_rule"]),
            (3, "present_conforme_origine_incertaine", []),
            (4, "present_conforme_origine_incertaine", [])]


def finalize(connection, batches, lines, decisions):
    state = connection.execute(sql.SQL("SELECT checkpoint, rejects FROM {} WHERE id = 1 FOR UPDATE")
                               .format(batches)).fetchone()
    if state is None:
        raise RuntimeError("lot absent")
    current = connection.execute(sql.SQL("SELECT line_id, disposition, reasons FROM {} ORDER BY line_id")
                                 .format(lines)).fetchall()
    if state[0]:
        return "REPLAY" if current == decisions and state[1] == 1 else "INCOMPATIBLE"
    if current:
        raise RuntimeError("dispositions inattendues avant finalisation")
    for number, disposition, reasons in decisions:
        connection.execute(sql.SQL("INSERT INTO {} (line_id, disposition, reasons) VALUES (%s, %s, %s)")
                           .format(lines), (number, disposition, reasons))
    rejects = sum(1 for _, disposition, _ in decisions if disposition == "rejet_divergence")
    connection.execute(sql.SQL("UPDATE {} SET checkpoint = true, rejects = %s WHERE id = 1").format(batches),
                       (rejects,))
    return "FINALIZED"


def snapshot(connection, batches, lines):
    batch = connection.execute(sql.SQL("SELECT checkpoint, rejects FROM {} WHERE id = 1").format(batches)).fetchone()
    rows = connection.execute(sql.SQL("SELECT line_id, disposition, reasons FROM {} ORDER BY line_id")
                              .format(lines)).fetchall()
    return batch, rows


def finalize_concurrently(observer, batches, lines, decisions):
    with internal_connect() as first, internal_connect() as second:
        first.execute("SET statement_timeout = '15s'")
        second.execute("SET statement_timeout = '15s'")
        first_pid = first.execute("SELECT pg_backend_pid()").fetchone()[0]
        second_pid = second.execute("SELECT pg_backend_pid()").fetchone()[0]
        first.execute("BEGIN")
        expect(finalize(first, batches, lines, decisions), "REPLAY", "La première répétition verrouille le bilan existant")
        outcome = {}

        def compete():
            try:
                second.execute("BEGIN")
                outcome["result"] = finalize(second, batches, lines, decisions)
                second.execute("COMMIT")
            except Exception as exc:
                outcome["error"] = exc
                try:
                    second.execute("ROLLBACK")
                except Exception:
                    pass

        thread = threading.Thread(target=compete, daemon=True)
        thread.start()
        try:
            wait_blocked(observer, second_pid, first_pid)
            expect(snapshot(observer, batches, lines), ((True, 1), decisions),
                   "Le bilan durable reste inchangé pendant l'attente")
            first.execute("COMMIT")
            thread.join(timeout=20)
            if thread.is_alive() or "error" in outcome:
                raise RuntimeError(f"finalisation concurrente non concluante : {outcome.get('error', 'délai')}")
            expect(outcome.get("result"), "REPLAY", "La répétition concurrente reconnaît le bilan existant")
        finally:
            if thread.is_alive():
                first.execute("ROLLBACK")
                thread.join(timeout=20)


def finalize_with_lost_response(observer, batches, lines, decisions):
    password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
    proxy = Proxy(host="postgres-internal")
    client = None
    try:
        client = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                 user="synapsia_admin", password=password, sslmode="disable", connect_timeout=10,
                                 autocommit=True, cursor_factory=psycopg.ClientCursor)
        client.execute("BEGIN")
        expect(finalize(client, batches, lines, decisions), "FINALIZED", "La finalisation interne prépare le bilan")
        expect(snapshot(observer, batches, lines), ((False, 0), []), "Le bilan non validé reste invisible")
        proxy.intercept_commit.set()
        try:
            client.execute("COMMIT")
        except psycopg.Error:
            print("OK La confirmation du commit interne n'est pas reçue", flush=True)
        else:
            raise RuntimeError("confirmation de commit interne inattendue")
        expect(proxy.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT interne est interceptée")
        client.close()
        with internal_connect() as retry:
            retry.execute("SET statement_timeout = '15s'")
            expect(snapshot(retry, batches, lines), ((True, 1), decisions),
                   "Une nouvelle connexion relit le bilan durable avant répétition")
            retry.execute("BEGIN")
            expect(finalize(retry, batches, lines, decisions), "REPLAY", "La reprise reconnaît le bilan sans recompter")
            retry.execute("COMMIT")
    finally:
        if client is not None:
            client.close()
        proxy.close()


def finalize_before_commit(decisions):
    # Separate internal batch: retain the original one for the lost-response scenario.
    suffix = uuid.uuid4().hex
    batches = sql.Identifier("spike03_precommit_batch_" + suffix)
    lines = sql.Identifier("spike03_precommit_lines_" + suffix)
    password = Path("/run/secrets/internal_db_password").read_text(encoding="utf-8").strip()
    with internal_connect() as observer:
        observer.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, checkpoint boolean NOT NULL, "
                                 "rejects integer NOT NULL)").format(batches))
        try:
            observer.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY, disposition text NOT NULL, "
                                     "reasons text[] NOT NULL)").format(lines))
            try:
                observer.execute(sql.SQL("INSERT INTO {} VALUES (1, false, 0)").format(batches))
                proxy = Proxy(host="postgres-internal")
                client = None
                try:
                    client = psycopg.connect(host="127.0.0.1", port=proxy.port, dbname="synapsia_internal",
                                             user="synapsia_admin", password=password, sslmode="disable", connect_timeout=10,
                                             autocommit=True, cursor_factory=psycopg.ClientCursor)
                    client.execute("BEGIN")
                    expect(finalize(client, batches, lines, decisions), "FINALIZED", "Le bilan du cas avant commit est préparé")
                    expect(snapshot(observer, batches, lines), ((False, 0), []), "Ce bilan non validé est invisible")
                    proxy.close()
                    print("OK Canal interne fermé avant l'envoi du commit", flush=True)
                    try:
                        client.execute("COMMIT")
                    except psycopg.Error:
                        print("OK Aucune confirmation du commit interne n'est reçue", flush=True)
                    else:
                        raise RuntimeError("confirmation de commit avant coupure inattendue")
                    client.close()
                    with internal_connect() as retry:
                        retry.execute("SET statement_timeout = '15s'")
                        retry.execute("BEGIN")
                        # Acquiring this row lock ensures the abandoned transaction has ended.
                        retry.execute(sql.SQL("SELECT id FROM {} WHERE id = 1 FOR UPDATE").format(batches)).fetchone()
                        expect(snapshot(retry, batches, lines), ((False, 0), []),
                               "La reprise constate l'absence du bilan avant finalisation")
                        expect(finalize(retry, batches, lines, decisions), "FINALIZED", "La reprise finalise le bilan une fois")
                        retry.execute("COMMIT")
                    expect(snapshot(observer, batches, lines), ((True, 1), decisions),
                           "Quatre dispositions et un seul rejet sont persistés")
                    with internal_connect() as repeat:
                        repeat.execute("BEGIN")
                        expect(finalize(repeat, batches, lines, decisions), "REPLAY", "Une répétition ne recompte aucun rejet")
                        repeat.execute("COMMIT")
                    expect(snapshot(observer, batches, lines), ((True, 1), decisions), "Le bilan répété reste inchangé")
                finally:
                    if client is not None:
                        client.close()
                    proxy.close()
            finally:
                observer.execute(sql.SQL("DROP TABLE {}").format(lines))
        finally:
            observer.execute(sql.SQL("DROP TABLE {}").format(batches))


def main():
    suffix = uuid.uuid4().hex
    target = sql.Identifier("spike03_mixed_target_" + suffix)
    batches = sql.Identifier("spike03_mixed_batch_" + suffix)
    lines = sql.Identifier("spike03_mixed_lines_" + suffix)
    password = Path("/run/secrets/target_writer_password").read_text(encoding="utf-8").strip()
    lock_key = secrets.randbelow(2**62) + 1
    with internal_connect() as internal, target_connect() as admin, target_connect() as observer:
        internal.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, checkpoint boolean NOT NULL, "
                                 "rejects integer NOT NULL)").format(batches))
        try:
            internal.execute(sql.SQL("CREATE TABLE {} (line_id integer PRIMARY KEY, disposition text NOT NULL, "
                                     "reasons text[] NOT NULL)").format(lines))
            try:
                admin.execute(sql.SQL('CREATE TABLE {} (region text COLLATE "C" NOT NULL, code bigint NOT NULL, '
                                      'payload text COLLATE "C" NOT NULL, value_date date NOT NULL, origin text NOT NULL, '
                                      'PRIMARY KEY (region, code))').format(target))
                try:
                    admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO synapsia_writer").format(target))
                    internal.execute(sql.SQL("INSERT INTO {} VALUES (1, false, 0)").format(batches))
                    for number in (1, 2):
                        region, code, payload, date = source_row(number)
                        admin.execute(sql.SQL("INSERT INTO {} VALUES (%s, %s, %s, %s, 'preexisting')").format(target),
                                      (region, code, "Autre-valeur" if number == 2 else payload, date))
                    expect(snapshot(internal, batches, lines), ((False, 0), []), "Intention du lot présente sans checkpoint")
                    proxy = Proxy()
                    writer = None
                    try:
                        writer = writer_connect(password, proxy.port, "127.0.0.1")
                        writer.execute("SET statement_timeout = '15s'")
                        writer.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
                        writer.execute("BEGIN")
                        provisional = [apply_row(writer, target, source_row(number)) for number in range(1, 5)]
                        expect(provisional, ["PRESENT_CONFORME", "TARGET_CONFLICT", "INSERTED", "INSERTED"],
                               "Quatre résultats provisoires distincts sont établis")
                        expect(observer.execute(sql.SQL("SELECT count(*) FROM {}").format(target)).fetchone()[0], 2,
                               "Les deux insertions non validées restent invisibles")
                        proxy.intercept_commit.set()
                        try:
                            writer.execute("COMMIT")
                        except psycopg.Error:
                            print("OK Le worker ne reçoit pas la confirmation du commit", flush=True)
                        else:
                            raise RuntimeError("confirmation de commit inattendue")
                        expect(proxy.commit_response_seen.wait(timeout=10), True, "La réponse COMMIT cible est interceptée")
                        writer.close()
                        expect(snapshot(internal, batches, lines), ((False, 0), []), "Aucun bilan ni checkpoint n'est encore validé")
                        with writer_connect(password) as recovery:
                            recovery.execute("SET statement_timeout = '15s'")
                            recovery.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
                            try:
                                observed = observer.execute(sql.SQL("SELECT code, payload, value_date::text, origin FROM {} ORDER BY code")
                                                            .format(target)).fetchall()
                                expected_target = [(n, "Autre-valeur" if n == 2 else source_row(n)[2], "2026-01-01",
                                                    "preexisting" if n in (1, 2) else "test-insert") for n in range(1, 5)]
                                expect(observed, expected_target, "Les quatre lignes cibles sont vérifiées indépendamment")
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
                                        # The second reason is a fixed synthetic independent validation observation.
                                        reasons = ["target_conflict"] + (["fixture_rule"] if number == 2 else [])
                                        decisions.append((number, "rejet_divergence", reasons))
                                expect(decisions, EXPECTED, "La reprise établit trois présences incertaines et un rejet")
                                interrupted = internal_connect()
                                try:
                                    interrupted.execute("BEGIN")
                                    expect(finalize(interrupted, batches, lines, decisions), "FINALIZED",
                                           "Bilan et checkpoint préparés dans une transaction")
                                    expect(snapshot(internal, batches, lines), ((False, 0), []),
                                           "Les changements non validés restent invisibles")
                                finally:
                                    interrupted.close()
                                expect(snapshot(internal, batches, lines), ((False, 0), []),
                                       "La fermeture annule le bilan préparé")
                                finalize_before_commit(decisions)
                                finalize_with_lost_response(internal, batches, lines, decisions)
                                finalize_concurrently(internal, batches, lines, decisions)
                                expect(snapshot(internal, batches, lines), ((True, 1), EXPECTED),
                                       "Un seul rejet distinct, quatre dispositions et checkpoint sont persistés")
                                internal.execute("BEGIN")
                                expect(finalize(internal, batches, lines, decisions), "REPLAY", "La répétition ne recompte aucune ligne")
                                internal.execute("COMMIT")
                                incompatible = [(number, disposition, ["target_conflict"] if number == 2 else reasons)
                                                for number, disposition, reasons in decisions]
                                internal.execute("BEGIN")
                                expect(finalize(internal, batches, lines, incompatible), "INCOMPATIBLE",
                                       "Une proposition avec motifs différents est refusée sous verrou")
                                internal.execute("COMMIT")
                                expect(snapshot(internal, batches, lines), ((True, 1), EXPECTED),
                                       "Bilan et compteur restent inchangés après la proposition incompatible")
                                expect(observer.execute(sql.SQL("SELECT code, payload, value_date::text, origin FROM {} ORDER BY code")
                                                        .format(target)).fetchall(), expected_target,
                                       "La cible reste inchangée sans réinsertion")
                            finally:
                                recovery.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
                    finally:
                        if writer is not None:
                            writer.close()
                        proxy.close()
                finally:
                    admin.execute(sql.SQL("DROP TABLE {}").format(target))
            finally:
                internal.execute(sql.SQL("DROP TABLE {}").format(lines))
        finally:
            internal.execute(sql.SQL("DROP TABLE {}").format(batches))
    print("Lot mixte expérimental ; SPIKE-03 reste non qualifié.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ÉCHEC / NON CONCLUANT : {type(exc).__name__}", file=sys.stderr, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
