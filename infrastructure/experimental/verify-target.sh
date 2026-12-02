#!/bin/sh
set -eu

# Verify authentication and privileges without writing to the target or printing credentials.
export PGPASSWORD="$(cat /run/secrets/target_writer_password)"
result="$(psql --host 127.0.0.1 --username synapsia_writer --dbname synapsia_target \
    --no-psqlrc --tuples-only --no-align --set ON_ERROR_STOP=1 <<'SQL'
SELECT has_table_privilege(current_user, 'public.experimental_clients', 'SELECT')
   AND has_table_privilege(current_user, 'public.experimental_clients', 'INSERT')
   AND NOT has_table_privilege(current_user, 'public.experimental_clients', 'UPDATE')
   AND NOT has_table_privilege(current_user, 'public.experimental_clients', 'DELETE')
   AND NOT has_schema_privilege(current_user, 'public', 'CREATE');
SQL
)"
unset PGPASSWORD
if [ "$result" != "t" ]; then
    echo "FAIL target writer privileges" >&2
    exit 1
fi
echo "OK target writer authentication and basic privileges"
