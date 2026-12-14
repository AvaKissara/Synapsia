#!/usr/bin/env python3
"""Synthetic AMQP worker; parent .NET process owns all PostgreSQL writes."""
import json
import os
import sys
import urllib.request

import pika


def main():
    if len(sys.argv) != 2:
        raise ValueError("File de test requise")
    queue = sys.argv[1]
    params = pika.URLParameters(os.environ["SYNAPSIA_PROBE_BROKER"])
    params.socket_timeout = 10
    params.blocked_connection_timeout = 10
    connection = pika.BlockingConnection(params)
    try:
        channel = connection.channel()
        method, properties, body = channel.basic_get(queue=queue, auto_ack=False)
        if method is None or properties is None or not properties.message_id:
            raise RuntimeError("Livraison ou identifiant absent")
        payload = json.loads(body)
        if payload["eventId"] != properties.message_id or not payload["executionId"]:
            raise RuntimeError("Identité du message incohérente")
        print("DELIVERY " + json.dumps(payload, separators=(",", ":")), flush=True)
        if os.environ.get("SYNAPSIA_PROBE_DELIVERY_DETAILS") == "1":
            print("REDELIVERED " + str(method.redelivered).lower(), flush=True)
        if os.environ.get("SYNAPSIA_PROBE_BARRIER") == "before_claim":
            print("READY_BEFORE_CLAIM", flush=True)
            sys.stdin.readline()
            raise RuntimeError("Interruption attendue avant commande")
        endpoint = os.environ.get("SYNAPSIA_PROBE_CLAIM_URL")
        if endpoint:
            secret = os.environ["SYNAPSIA_PROBE_WORKER_SECRET"]
            claim_payload = dict(payload)
            attempt_id = os.environ.get("SYNAPSIA_PROBE_ATTEMPT_ID")
            if attempt_id:
                claim_payload["attemptId"] = attempt_id
            request = urllib.request.Request(endpoint, data=json.dumps(claim_payload).encode("utf-8"), method="POST",
                                             headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=10) as response:
                result = json.load(response)
            if result.get("status") not in ("created", "existing"):
                raise RuntimeError("Prise en charge non confirmée")
            print("CLAIM_ACCEPTED", flush=True)
            if os.environ.get("SYNAPSIA_PROBE_DELIVERY_DETAILS") == "1":
                print("CLAIM_STATUS " + result["status"], flush=True)
        elif sys.stdin.readline().strip() != "CLAIM_COMMITTED":
            raise RuntimeError("Prise en charge non confirmée")
        if os.environ.get("SYNAPSIA_PROBE_BARRIER") == "before_ack":
            print("READY_BEFORE_ACK", flush=True)
            sys.stdin.readline()
            raise RuntimeError("Interruption attendue avant acquittement")
        channel.basic_ack(method.delivery_tag)
        channel.queue_declare(queue=queue, passive=True)
        print("ACK_PROCESSED", flush=True)
        # Parent must terminate this process at the barrier.
        if sys.stdin.readline() != "":
            raise RuntimeError("Interruption attendue")
        return 1
    finally:
        if connection.is_open:
            connection.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"WORKER ÉCHEC : {type(error).__name__}", file=sys.stderr, flush=True)
        sys.exit(1)
