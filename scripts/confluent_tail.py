#!/usr/bin/env python3
"""
Watch a BrewPOS topic on Confluent Cloud (read-only, as brewpos-observer).

    make confluent-tail                      # orders.raw, new records only
    make confluent-tail TOPIC=orders FROM=beginning

For each record: partition/offset, key, the Kafka timestamp, and - for order documents - how long after the order's
updatedAt it reached Kafka. That gap is story 2's "Submit to topic" latency (Edge Server sync + Capella + connector).
Uses CONFLUENT_BOOTSTRAP / CONFLUENT_OBSERVER_KEY / CONFLUENT_OBSERVER_SECRET from .env (written by make confluent-up).
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from confluent_kafka import Consumer, KafkaException

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from confluent import read_env  # noqa: E402


def iso_ms(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--topic", default="orders.raw")
    parser.add_argument("--from", dest="start", choices=["latest", "beginning"], default="latest")
    parser.add_argument("--full", action="store_true", help="print each whole value, not a one-line summary")
    args = parser.parse_args()

    env = read_env()
    missing = [k for k in ("CONFLUENT_BOOTSTRAP", "CONFLUENT_OBSERVER_KEY", "CONFLUENT_OBSERVER_SECRET") if not env.get(k)]
    if missing:
        sys.exit(f"{', '.join(missing)} blank in .env - run: make confluent-up")

    consumer = Consumer({
        "bootstrap.servers": env["CONFLUENT_BOOTSTRAP"],
        "security.protocol": "SASL_SSL",
        "sasl.mechanisms": "PLAIN",
        "sasl.username": env["CONFLUENT_OBSERVER_KEY"],
        "sasl.password": env["CONFLUENT_OBSERVER_SECRET"],
        "group.id": f"brewpos-observer-tail-{uuid.uuid4().hex[:8]}",  # throwaway group: never moves anyone's offsets
        "auto.offset.reset": "earliest" if args.start == "beginning" else "latest",
        "enable.auto.commit": False,
    })
    consumer.subscribe([args.topic])
    print(f"Watching {args.topic} from {args.start} - Ctrl-C to stop", flush=True)
    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                raise KafkaException(msg.error())
            key = (msg.key() or b"").decode(errors="replace")
            kafka_ms = msg.timestamp()[1]
            raw = (msg.value() or b"").decode(errors="replace")
            when = datetime.fromtimestamp(kafka_ms / 1000, timezone.utc).strftime("%H:%M:%S.%f")[:-3]
            line = f"p{msg.partition()} @{msg.offset()}  {when}Z  key={key}"
            try:
                doc = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                doc = None
            if isinstance(doc, dict):
                updated = iso_ms(doc.get("updatedAt"))
                lag = f"  {kafka_ms - updated} ms after updatedAt" if updated else ""
                line += f"  {doc.get('storeId', '?')} {doc.get('orderStatus', doc.get('status', '?'))} total={doc.get('total', '?')}{lag}"
            elif not raw:
                line += "  (tombstone: document deleted or expired)"
            else:
                line += f"  (not JSON) {raw[:80]}"
            print(line, flush=True)
            if args.full and raw:
                print(json.dumps(doc, indent=2) if doc is not None else raw, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        consumer.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
