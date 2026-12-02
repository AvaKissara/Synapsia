#!/bin/sh
set -eu

# Read before the official entrypoint drops privileges for database initialization.
export TARGET_WRITER_PASSWORD="$(cat /run/secrets/target_writer_password)"
exec docker-entrypoint.sh postgres
