#!/usr/bin/env python3
"""
Story 7: the HQ bridge. Consumes `orders`, `sales_per_store_minute` and `store_alerts` from Confluent Cloud and
streams them to the Head Office screen over SSE. Browsers can't speak Kafka, and API keys must stay on a server.

    make hq                         # http://localhost:8600
    curl -N localhost:8600/hq/stream

Endpoints: GET /hq/stream (SSE), GET /hq/snapshot, POST /hq/finance/query, GET /hq/health.

- Reads as brewpos-hq-bridge (read-only) with **read_uncommitted**: Flink's exactly-once commits make committed reads
  about 31 s late, uncommitted about 0.05 s (story 3).
- Starts from the beginning of today (UTC) every time and keeps state in memory, so a restart rebuilds the same
  snapshot. Offsets are never committed, and partitions are assigned directly (no group join), so a restart is instant.
- `orders` is at-least-once (simulator writes arrive twice), so repeated (order_id, status, updated_at) are dropped.
- Sales are upserts keyed by (store_id, minute): the latest value wins, never a sum (story 4).
- Store status comes only from alerts: QUIET -> quiet, BACK -> live (story 5).
- No secret ever leaves this process: responses carry topic data only.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import sys
import threading
import time
from collections import deque
from decimal import Decimal
from pathlib import Path

from confluent_kafka import OFFSET_END, Consumer, TopicPartition
from confluent_kafka.schema_registry import SchemaRegistryClient
from confluent_kafka.schema_registry.avro import AvroDeserializer
from confluent_kafka.serialization import MessageField, SerializationContext
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from confluent import read_env  # noqa: E402

TOPICS = ["orders", "sales_per_store_minute", "store_alerts"]
# The chain's real stores. store_alerts is keyed on a heartbeat's `source`, so any stray source (a test doc, a typo)
# would otherwise become a Head Office tile, and come back on every restart since the topic is read from the start.
STORES = {s["storeId"] for s in json.loads((ROOT / "data" / "samples" / "stores.json").read_text())}
WEBAPP_ORIGINS = ["http://localhost:6173", "http://127.0.0.1:6173"]
RECENT_ORDERS = 50


def jsonable(v):
    if isinstance(v, dt.datetime):
        return v.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


def start_of_today_ms() -> int:
    today = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(today.timestamp() * 1000)


class State:
    """Everything the Head Office page needs, rebuilt from today's events."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.seen: set[tuple] = set()                       # (order_id, status, updated_at) already applied
        self.orders: dict[str, dict] = {}                   # order_id -> latest event
        self.sales: dict[tuple, dict] = {}                  # (store_id, minute) -> latest row
        self.alerts: dict[tuple, dict] = {}                 # (store_id, kind, last_order_at) -> latest row
        self.stores: dict[str, dict] = {}                   # store_id -> {status, last_order_at, ...}
        self.order_times: deque[float] = deque()            # Kafka arrival time of each new order, last 60 s
        self.lag: dict[str, int] = {t: 0 for t in TOPICS}
        self.assigned: dict[str, int] = {t: 0 for t in TOPICS}

    def store(self, store_id: str) -> dict:
        return self.stores.setdefault(store_id, {"store_id": store_id, "status": "LIVE", "last_order_at": None,
                                                 "status_since": None})

    def apply_order(self, v: dict, arrived_ms: int) -> dict | None:
        key = (v["order_id"], v["status"], v["updated_at"])
        if key in self.seen:
            return None
        self.seen.add(key)
        arrived = dt.datetime.fromtimestamp(arrived_ms / 1000, dt.timezone.utc)
        ev = dict(v, arrived_at=arrived, lag_seconds=round((arrived - v["created_at"]).total_seconds(), 1))
        first = v["order_id"] not in self.orders
        if first:
            ev["first_seen"] = True
            ev["first_arrived_at"] = arrived
        else:
            prev = self.orders[v["order_id"]]
            ev["created_at"] = min(ev["created_at"], prev["created_at"])
            ev["first_arrived_at"] = prev["first_arrived_at"]
            ev["lag_seconds"] = round((prev["first_arrived_at"] - ev["created_at"]).total_seconds(), 1)
        self.orders[v["order_id"]] = ev
        if len(self.orders) > 5000:                         # keep memory bounded on a long day
            for oid in sorted(self.orders, key=lambda o: self.orders[o]["created_at"])[:1000]:
                del self.orders[oid]
        s = self.store(v["store_id"])
        if s["last_order_at"] is None or v["created_at"] > s["last_order_at"]:
            s["last_order_at"] = v["created_at"]
        if first and arrived_ms / 1000 > time.time() - 60:
            self.order_times.append(arrived_ms / 1000)
        return ev

    def apply_sales(self, key: tuple, v: dict | None) -> None:
        if v is None:
            self.sales.pop(key, None)
        else:
            self.sales[key] = v
            self.store(v["store_id"])

    def apply_alert(self, key: tuple, v: dict | None) -> None:
        if v is None:
            self.alerts.pop(key, None)
            return
        self.alerts[key] = v
        s = self.store(v["store_id"])
        latest = max((a for a in self.alerts.values() if a["store_id"] == v["store_id"]),
                     key=lambda a: a["detected_at"])
        s["status"] = "QUIET" if latest["kind"] == "QUIET" else "LIVE"
        s["status_since"] = latest["detected_at"]

    def snapshot(self) -> dict:
        with self.lock:
            today = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            recent = sorted(self.orders.values(), key=lambda o: o["first_arrived_at"], reverse=True)[:RECENT_ORDERS]
            sales = sorted((r for r in self.sales.values() if r["minute"] >= today),   # today's, for the tile totals
                           key=lambda r: (r["store_id"], r["minute"]))
            arrivals: dict[tuple, int] = {}                 # orders per store per minute they ARRIVED (slide 20 toggle)
            for o in self.orders.values():
                k = (o["store_id"], o["first_arrived_at"].replace(second=0, microsecond=0))
                arrivals[k] = arrivals.get(k, 0) + 1
            alerts = sorted(self.alerts.values(), key=lambda a: a["detected_at"], reverse=True)
            open_alerts = [a for a in alerts if a["kind"] == "QUIET"
                           and self.stores.get(a["store_id"], {}).get("status") == "QUIET"
                           and a["detected_at"] == self.stores[a["store_id"]]["status_since"]]
            return jsonable({"stores": sorted(self.stores.values(), key=lambda s: s["store_id"]),
                             "orders": recent, "sales": sales,
                             "arrivals": [{"store_id": k[0], "minute": k[1], "orders": n} for k, n in sorted(arrivals.items())], "alerts": alerts[:20], "open_alerts": open_alerts})

    def health(self) -> dict:
        with self.lock:
            now = time.time()
            while self.order_times and self.order_times[0] < now - 60:
                self.order_times.popleft()
            return {"lag": dict(self.lag), "orders_per_minute": len(self.order_times),
                    "assigned_partitions": dict(self.assigned)}


class Bridge:
    def __init__(self) -> None:
        env = read_env()
        missing = [k for k in ("CONFLUENT_BOOTSTRAP", "CONFLUENT_HQ_KEY", "CONFLUENT_HQ_SECRET",
                               "SCHEMA_REGISTRY_URL", "SCHEMA_REGISTRY_KEY", "SCHEMA_REGISTRY_SECRET") if not env.get(k)]
        if missing:
            sys.exit(f"Missing in .env: {', '.join(missing)} - run: make confluent-deploy")
        self.env = env
        self.state = State()
        self.clients: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self.stopping = threading.Event()
        sr = SchemaRegistryClient({"url": env["SCHEMA_REGISTRY_URL"],
                                   "basic.auth.user.info": f"{env['SCHEMA_REGISTRY_KEY']}:{env['SCHEMA_REGISTRY_SECRET']}"})
        self.avro = AvroDeserializer(sr)
        self.thread = threading.Thread(target=self.run, name="hq-consumer", daemon=True)

    def broadcast(self, kind: str, data: dict) -> None:
        msg = f"event: {kind}\ndata: {json.dumps(jsonable(data))}\n\n"
        for loop, q in list(self.clients):
            loop.call_soon_threadsafe(q.put_nowait, msg)

    def on_assign(self, consumer: Consumer, partitions: list[TopicPartition]) -> None:
        since = start_of_today_ms()
        wanted = [TopicPartition(p.topic, p.partition, since) for p in partitions]
        found = consumer.offsets_for_times(wanted, timeout=10)
        for p in found:
            if p.offset < 0:                                # nothing from today yet on this partition
                p.offset = OFFSET_END
        with self.state.lock:
            for t in TOPICS:
                self.state.assigned[t] = sum(1 for p in found if p.topic == t)
        consumer.assign(found)

    def decode(self, msg, field: MessageField):
        raw = msg.value() if field == MessageField.VALUE else msg.key()
        return None if raw is None else self.avro(raw, SerializationContext(msg.topic(), field))

    def run(self) -> None:
        e = self.env
        consumer = Consumer({
            "bootstrap.servers": e["CONFLUENT_BOOTSTRAP"], "security.protocol": "SASL_SSL", "sasl.mechanisms": "PLAIN",
            "sasl.username": e["CONFLUENT_HQ_KEY"], "sasl.password": e["CONFLUENT_HQ_SECRET"],
            "group.id": "hq-bridge", "isolation.level": "read_uncommitted",
            "enable.auto.commit": False, "auto.offset.reset": "earliest",
        })
        # Assign partitions directly instead of joining the group: offsets are never committed, and a restart
        # then starts reading at once instead of waiting ~45 s for the old member's session to expire.
        meta = consumer.list_topics(timeout=15)
        self.on_assign(consumer, [TopicPartition(t, p) for t in TOPICS for p in meta.topics[t].partitions])
        last_health = 0.0
        try:
            while not self.stopping.is_set():
                msg = consumer.poll(0.5)
                if msg is not None and not msg.error():
                    self.handle(msg)
                elif msg is not None:
                    print(f"kafka: {msg.error()}", file=sys.stderr)
                if time.time() - last_health >= 5:
                    last_health = time.time()
                    self.update_lag(consumer)
                    self.broadcast("health", self.state.health())
        finally:
            consumer.close()

    def handle(self, msg) -> None:
        topic, value = msg.topic(), self.decode(msg, MessageField.VALUE)
        st = self.state
        if topic == "orders":
            if value is None:
                return
            with st.lock:
                ev = st.apply_order(value, msg.timestamp()[1])
            if ev:
                self.broadcast("order", ev)
            return
        if value is not None and value.get("store_id") not in STORES:
            return                                          # not one of the chain's stores, see STORES
        if value is not None:
            key = ((value["store_id"], value["minute"]) if topic == "sales_per_store_minute"
                   else (value["store_id"], value["kind"], value["last_order_at"]))
        else:                                               # tombstone: the key says what was deleted
            k = self.decode(msg, MessageField.KEY) or {}
            key = tuple(k.values())
        with st.lock:
            if topic == "sales_per_store_minute":
                st.apply_sales(key, value)
            else:
                st.apply_alert(key, value)
                store = st.stores.get(value["store_id"]) if value else None
        if value is not None:
            self.broadcast("sales" if topic == "sales_per_store_minute" else "alert",
                           value if topic == "sales_per_store_minute" else dict(value, store_status=store["status"]))

    def update_lag(self, consumer: Consumer) -> None:
        try:
            parts = consumer.assignment()
            positions = consumer.position(parts)
            lag = {t: 0 for t in TOPICS}
            for p in positions:
                _, high = consumer.get_watermark_offsets(p, timeout=5, cached=True)
                if p.offset >= 0 and high >= 0:
                    lag[p.topic] += max(0, high - p.offset)
            with self.state.lock:
                self.state.lag = lag
        except Exception as exc:                            # lag is informational; never kill the consumer
            print(f"lag: {exc}", file=sys.stderr)


bridge: Bridge | None = None
app = FastAPI(title="BrewPOS HQ bridge")
app.add_middleware(CORSMiddleware, allow_origins=WEBAPP_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["*"])


@app.on_event("startup")
def startup() -> None:
    global bridge
    bridge = Bridge()
    bridge.thread.start()


@app.on_event("shutdown")
def shutdown() -> None:
    if bridge:
        bridge.stopping.set()


@app.get("/hq/stream")
async def stream():
    loop, q = asyncio.get_running_loop(), asyncio.Queue()
    client = (loop, q)
    bridge.clients.add(client)

    async def events():
        try:
            yield "retry: 2000\n\n"
            while True:
                try:
                    yield await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            bridge.clients.discard(client)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/hq/snapshot")
def snapshot():
    return bridge.state.snapshot()


@app.get("/hq/health")
def health():
    h = bridge.state.health()
    return {"ok": bridge.thread.is_alive(), "consumer_alive": bridge.thread.is_alive(),
            "topics_assigned": {t: n > 0 for t, n in h["assigned_partitions"].items()}, **h}


class FinanceQuery(BaseModel):
    query: str = "today"                                    # "today" or "outage"
    day: str | None = None
    store: str = "10492"
    start: str | None = None                                # ISO, UTC
    end: str | None = None


@app.post("/hq/finance/query")
def finance(q: FinanceQuery):
    import finance_query as fq                              # DuckDB + Tableflow (story 6)
    t0 = time.time()
    try:
        if q.query == "outage":
            if not (q.start and q.end):
                raise HTTPException(400, "outage needs start and end")
            cols, rows = fq.run_query("finance_outage_orders.sql", store=q.store, start=fq.utc(q.start),
                                      end=fq.utc(q.end))
        else:
            day = q.day or dt.datetime.now(dt.timezone.utc).date().isoformat()
            cols, rows = fq.run_query("finance_today.sql", day=day)
    except SystemExit as exc:                               # finance_query exits with a message on setup problems
        raise HTTPException(503, str(exc))
    return {"columns": cols, "rows": [[jsonable(v) if not isinstance(v, (dt.datetime, dt.date)) else str(v)
                                       for v in r] for r in rows],
            "elapsed_ms": round((time.time() - t0) * 1000)}
