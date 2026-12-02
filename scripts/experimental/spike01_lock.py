#!/usr/bin/env python3
"""First, deliberately narrow, advisory-lock experiment; run from repo root."""

import queue
import secrets
import subprocess
import sys
import threading
import uuid


LOCK_KEY = 731490001
TIMEOUT_SECONDS = 30
PSQL = [
    "docker", "compose", "exec", "-T", "postgres-target", "sh", "-c",
    'export PGPASSWORD="$(cat /run/secrets/target_writer_password)"; '
    'exec psql -X -q -A -t -v ON_ERROR_STOP=1 -h 127.0.0.1 '
    '-U synapsia_writer -d synapsia_target',
]


class Session:
    def __init__(self):
        self.proc = subprocess.Popen(
            PSQL, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.lines.put(None)

    def execute(self, sql):
        marker = "END_" + uuid.uuid4().hex
        self.proc.stdin.write(sql + "\n\\echo " + marker + "\n")
        self.proc.stdin.flush()
        lines = []
        while True:
            try:
                line = self.lines.get(timeout=TIMEOUT_SECONDS)
            except queue.Empty as exc:
                raise RuntimeError("Délai dépassé en attendant psql") from exc
            if line is None:
                raise RuntimeError("Session psql terminée : " + " | ".join(lines))
            if line == marker:
                return [item for item in lines if item]
            lines.append(line)

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def expect(actual, expected, message):
    if actual != expected:
        raise RuntimeError(f"{message} : attendu {expected!r}, obtenu {actual!r}")
    print("OK", message, flush=True)


def main():
    # Random positive bigint identifiers avoid modifying any existing fixture.
    base = secrets.randbelow(2**61) * 2 + 1
    name = "spike01_" + uuid.uuid4().hex
    sessions = []
    try:
        for _ in range(3):
            sessions.append(Session())
        a, b, control = sessions
        expect(a.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "A acquiert le verrou de session")
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["f"],
               "B ne peut pas acquérir le verrou détenu par A")
        a.execute(f"BEGIN; INSERT INTO public.experimental_clients VALUES ({base}, '{name}_a'); COMMIT;")
        expect(control.execute(f"SELECT name FROM public.experimental_clients WHERE client_id = {base};"),
               [name + "_a"], "L'écriture validée de A est visible indépendamment")
        expect(a.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "A libère le verrou")
        expect(b.execute(f"SELECT pg_try_advisory_lock({LOCK_KEY});"), ["t"],
               "B acquiert le verrou après libération")
        b.execute(f"BEGIN; INSERT INTO public.experimental_clients VALUES ({base + 1}, '{name}_b'); COMMIT;")
        expect(control.execute(f"SELECT count(*) FROM public.experimental_clients WHERE client_id IN ({base}, {base + 1}) AND name IN ('{name}_a', '{name}_b');"),
               ["2"], "Les deux écritures attendues sont visibles dans la cible")
        expect(b.execute(f"SELECT pg_advisory_unlock({LOCK_KEY});"), ["t"],
               "B libère le verrou")
        print(f"Identifiants synthétiques conservés : {base}, {base + 1}")
        print("Résultat limité au scénario nominal ; SPIKE-01 reste non qualifié.")
    finally:
        for session in sessions:
            session.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ÉCHEC / NON CONCLUANT : {exc}", file=sys.stderr)
        sys.exit(1)
