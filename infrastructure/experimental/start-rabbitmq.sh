#!/bin/sh
set -eu

# The official image accepts these variables only when a new broker is initialized.
export RABBITMQ_DEFAULT_USER=synapsia_experimental
export RABBITMQ_DEFAULT_PASS="$(cat /run/secrets/rabbitmq_password)"
exec docker-entrypoint.sh rabbitmq-server
