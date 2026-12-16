"""Simulated outside providers (generic, not real companies): payments ("payflow"), a CRM and an
accounting ledger, plus a subscriber endpoint for outbound webhooks. They misbehave on purpose so
the hub's guarantees are tested: duplicate webhooks, rate limits, random 5xx, and ambiguous
failures (the ledger sometimes creates the invoice and still answers 500)."""

import asyncio
import hashlib
import hmac
import json
import os
import random
import time
import uuid
from collections import deque

import httpx
from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse

app = FastAPI(title="provider simulators")
SECRETS = {p: os.environ.get(f"SECRET_{p.upper()}", f"{p}-lab-only") for p in ("payflow", "crm", "ledger")}
HUB = os.environ.get("HUB_WEBHOOK_URL", "http://kong:8000/webhooks")
CRM_LIMIT = int(os.environ.get("CRM_RPS", "50"))
FAIL = float(os.environ.get("FAILURE_RATE", "1.0"))  # 0 turns all injected failures off (for screenshots)

state: dict = {}


def reset():
    state.update(customers={}, invoices={}, subscriber_seen={}, crm_window=deque(), currencies={"EUR", "USD", "GBP"},
                 counters={k: 0 for k in ("webhooks_sent", "webhook_duplicates_sent", "crm_upserts", "crm_429",
                                          "crm_503", "ledger_created", "ledger_idempotent_hits", "ledger_500",
                                          "ledger_500_after_create", "ledger_422", "subscriber_ok",
                                          "subscriber_503", "subscriber_bad_signature")})


reset()


def sign(secret: str, body: bytes) -> str:
    t = int(time.time())
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def chance(p: float) -> bool:
    return random.random() < p * FAIL


@app.post("/payflow/admin/burst")
async def burst(count: int = 100, duplicate_rate: float = 0.1, invalid_rate: float = 0.02, concurrency: int = 32,
                prefix: str = "evt"):
    """Send `count` payment.succeeded webhooks; some are sent twice (same id), some carry a currency
    the ledger rejects (permanent failure, ends in the dead-letter queue)."""
    events = []
    for i in range(count):
        amount = random.randint(500, 250_000)
        events.append({"id": f"{prefix}_{uuid.uuid4().hex[:16]}", "type": "payment.succeeded", "created": int(time.time()),
                       "data": {"amount_cents": amount, "currency": "XXX" if random.random() < invalid_rate else "EUR",
                                "customer": {"external_id": f"cus_{random.randint(1, 3000):05d}",
                                             "email": f"buyer{i}@example.com", "name": f"Buyer {i}"}}})
    sends = events + [e for e in events if random.random() < duplicate_rate]
    random.shuffle(sends)
    sem = asyncio.Semaphore(concurrency)
    statuses: dict[int, int] = {}
    async with httpx.AsyncClient(timeout=30) as client:
        async def one(e):
            body = json.dumps(e).encode()
            async with sem:
                for attempt in range(5):  # providers retry on 5xx and timeouts, like real ones
                    try:
                        r = await client.post(f"{HUB}/payflow", content=body,
                                              headers={"content-type": "application/json",
                                                       "webhook-signature": sign(SECRETS["payflow"], body)})
                        if r.status_code < 500:
                            statuses[r.status_code] = statuses.get(r.status_code, 0) + 1
                            return
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.5 * (attempt + 1))
                statuses[0] = statuses.get(0, 0) + 1

        t0 = time.perf_counter()
        await asyncio.gather(*(one(e) for e in sends))
        elapsed = time.perf_counter() - t0
    state["counters"]["webhooks_sent"] += len(sends)
    state["counters"]["webhook_duplicates_sent"] += len(sends) - len(events)
    return {"unique_events": len(events), "sent": len(sends), "invalid": sum(e["data"]["currency"] == "XXX" for e in events),
            "statuses": statuses, "seconds": round(elapsed, 2), "per_second": round(len(sends) / elapsed, 1)}


@app.put("/crm/customers/{external_id}")
async def crm_upsert(external_id: str, request: Request):
    now = time.monotonic()
    w = state["crm_window"]
    while w and now - w[0] > 1:
        w.popleft()
    if len(w) >= CRM_LIMIT:
        state["counters"]["crm_429"] += 1
        return JSONResponse({"error": "rate limited"}, status_code=429, headers={"retry-after": "1"})
    w.append(now)
    if chance(0.05):
        state["counters"]["crm_503"] += 1
        return JSONResponse({"error": "unavailable"}, status_code=503)
    body = await request.json()
    state["customers"][external_id] = body
    state["counters"]["crm_upserts"] += 1
    return {"id": external_id, **body}


@app.post("/ledger/invoices")
async def ledger_invoice(request: Request, idempotency_key: str | None = Header(default=None)):
    if not idempotency_key:
        return JSONResponse({"error": "Idempotency-Key required"}, status_code=400)
    body = await request.json()
    if idempotency_key in state["invoices"]:
        state["counters"]["ledger_idempotent_hits"] += 1
        return state["invoices"][idempotency_key]
    if body.get("currency") not in state["currencies"]:
        state["counters"]["ledger_422"] += 1
        return JSONResponse({"error": f"unsupported currency {body.get('currency')}"}, status_code=422)
    if chance(0.08):
        state["counters"]["ledger_500"] += 1
        return JSONResponse({"error": "internal"}, status_code=500)
    invoice = {"invoice_id": f"inv_{uuid.uuid4().hex[:12]}", **body}
    state["invoices"][idempotency_key] = invoice
    state["counters"]["ledger_created"] += 1
    if chance(0.03):  # created, but the answer is lost: only idempotency keys make the retry safe
        state["counters"]["ledger_500_after_create"] += 1
        return JSONResponse({"error": "timeout"}, status_code=500)
    return JSONResponse(invoice, status_code=201)


@app.post("/subscriber/hooks")
async def subscriber(request: Request, webhook_signature: str = Header(default=""), webhook_id: str = Header(default="")):
    body = await request.body()
    secret = os.environ.get("SUBSCRIBER_SECRET", "")
    parts = dict(p.split("=", 1) for p in webhook_signature.split(",") if "=" in p)
    expected = hmac.new(secret.encode(), f"{parts.get('t', '')}.".encode() + body, hashlib.sha256).hexdigest()
    if secret and not hmac.compare_digest(expected, parts.get("v1", "")):
        state["counters"]["subscriber_bad_signature"] += 1
        return JSONResponse({"error": "bad signature"}, status_code=401)
    if chance(0.2):
        state["counters"]["subscriber_503"] += 1
        return JSONResponse({"error": "busy"}, status_code=503)
    state["subscriber_seen"][webhook_id] = state["subscriber_seen"].get(webhook_id, 0) + 1
    state["counters"]["subscriber_ok"] += 1
    return {"ok": True}


@app.get("/stats")
async def stats():
    seen = state["subscriber_seen"]
    return {**state["counters"], "customers": len(state["customers"]), "invoices": len(state["invoices"]),
            "subscriber_unique_events": len(seen), "subscriber_duplicate_deliveries": sum(v - 1 for v in seen.values())}


@app.post("/admin/reset")
async def admin_reset():
    reset()
    return {"ok": True}


@app.post("/admin/currencies")
async def add_currency(code: str):
    """The provider starts supporting a currency: lets dead-lettered payments be replayed."""
    state["currencies"].add(code)
    return {"currencies": sorted(state["currencies"])}


@app.post("/admin/subscriber-secret")
async def subscriber_secret(secret: str):
    os.environ["SUBSCRIBER_SECRET"] = secret
    return {"ok": True}


@app.get("/health")
async def health():
    return Response("ok")
