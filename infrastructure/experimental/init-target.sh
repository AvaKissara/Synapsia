#!/bin/sh
(
set -eu

# Executed only when the target volume is first initialized, by its admin account.
: "${TARGET_WRITER_PASSWORD:?target writer password must be available during initialization}"
psql --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv writer_password TARGET_WRITER_PASSWORD
CREATE ROLE synapsia_writer LOGIN PASSWORD :'writer_password';
CREATE TABLE public.experimental_clients (
    client_id bigint PRIMARY KEY,
    name text NOT NULL
);
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON TABLE public.experimental_clients FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO synapsia_writer;
GRANT SELECT, INSERT ON public.experimental_clients TO synapsia_writer;
SQL
unset TARGET_WRITER_PASSWORD
)
