"""Chaos test: proves exactly-once side effects under duplicates, rate limits and provider failures.

Usage: python scripts/chaos.py [events]   (stack running; hub API via Kong on :8000, providers on :9000)
Writes load/results/chaos.json."""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KONG, PROV = "http://127.0.0.1:8000", "http://127.0.0.1:9000"
KEY = {"apikey": "operator-lab-only-key"}
N = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
checks: list[tuple[bool, str, object]] = []


def req(method, url, body=None, headers=None, timeout=600):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json", **(headers or {})})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read() or b"null")


def check(ok, name, detail):
    checks.append((bool(ok), name, detail))
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)


def psql(sql):
    out = subprocess.run(["docker", "compose", "exec", "-T", "db", "psql", "-U", "hub", "-d", "hub", "-tAc", sql],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def wait_settled(expected, timeout_s=900):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        s = req("GET", f"{KONG}/api/stats", headers=KEY)
        if s["events"] >= expected and s["done"] + s["dead"] >= s["events"]:
            return s, time.time() - t0
        time.sleep(2)
    return req("GET", f"{KONG}/api/stats", headers=KEY), time.time() - t0


leftover = psql("SELECT (SELECT count(*) FROM subscriptions) + (SELECT count(*) FROM inbox) + (SELECT count(*) FROM dead_letters)")
if leftover != "0":
    sys.exit(f"the hub database holds {leftover} rows from an earlier run (old subscriptions keep delivering with old secrets); "
             "start clean: docker compose down -v && docker compose up -d --build")

req("POST", f"{PROV}/admin/reset")
sub =req("POST", f"{KONG}/api/subscriptions", {"url": "http://providers:9000/subscriber/hooks", "event_types": ["invoice.created"]}, KEY)
req("POST", f"{PROV}/admin/subscriber-secret?secret={sub['secret']}")
before = req("GET", f"{KONG}/api/stats", headers=KEY)

t0 = time.time()
burst = req("POST", f"{PROV}/payflow/admin/burst?count={N}&duplicate_rate=0.1&invalid_rate=0.02&concurrency=64&prefix=chaos")
print("burst", burst, flush=True)
stats, settle_s = wait_settled(before["events"] + burst["unique_events"])
total_s = time.time() - t0
prov = req("GET", f"{PROV}/stats")
new_events = stats["events"] - before["events"]
valid = burst["unique_events"] - burst["invalid"]

check(burst["statuses"].get("200", 0) == burst["unique_events"], "first deliveries accepted (200)", burst["statuses"])
check(burst["statuses"].get("208", 0) == burst["sent"] - burst["unique_events"], "duplicate deliveries answered 208, no new work", burst["statuses"].get("208"))
check(new_events == burst["unique_events"], "one inbox row per unique event", f"{new_events} of {burst['unique_events']}")
check(prov["invoices"] == valid, "one invoice per valid payment", f"{prov['invoices']} invoices, {valid} valid payments")
check(prov["ledger_created"] == prov["invoices"], "no invoice created twice", f"created {prov['ledger_created']}, unique {prov['invoices']}")
check(stats["dead"] - before["dead"] == burst["invalid"], "exactly the invalid payments dead-lettered", f"{stats['dead'] - before['dead']} dead, {burst['invalid']} invalid")
check(int(psql("SELECT count(*) FROM inbox WHERE started_at IS NULL")) == 0, "every event started a workflow (outbox drained)", "0 not started")

# Outbound deliveries keep retrying after payments settle (subscriber fails 20%): wait for them.
t1 = time.time()
while time.time() - t1 < 300:
    p2 = req("GET", f"{PROV}/stats")
    pending = int(psql("SELECT count(*) FROM deliveries WHERE status = 'pending'"))
    if p2["subscriber_unique_events"] >= valid and pending == 0:
        break
    time.sleep(2)
p2 = req("GET", f"{PROV}/stats")
check(p2["subscriber_unique_events"] == valid, "every invoice.created reached the subscriber",
      f"{p2['subscriber_unique_events']} of {valid}; {p2['subscriber_503']} failed attempts retried")

audit = req("GET", f"{KONG}/api/audit/verify", headers=KEY)
check(audit["intact"], "audit chain intact", f"{audit['entries']} entries")
tamper = psql("BEGIN; UPDATE audit_log SET detail = '{\"forged\": true}' WHERE seq = (SELECT max(seq) / 2 FROM audit_log); "
              "SELECT audit_verify(); ROLLBACK;").splitlines()
broken = next((line for line in tamper if line.isdigit()), None)
check(broken is not None, "a forged audit row is detected (in a rolled-back transaction)", f"first broken seq {broken}")

# Replay: the ledger starts supporting XXX; replaying the dead letters now creates each invoice once.
req("POST", f"{PROV}/admin/currencies?code=XXX")
dls = [d for d in req("GET", f"{KONG}/api/dead-letters", headers=KEY) if d["kind"] == "payment_sync" and d["ref"].startswith("payflow:chaos_")]
for d in dls:
    req("POST", f"{KONG}/api/dead-letters/{d['id']}/replay", headers=KEY)
t2 = time.time()
while time.time() - t2 < 120 and req("GET", f"{PROV}/stats")["invoices"] < valid + len(dls):
    time.sleep(1)
p3 = req("GET", f"{PROV}/stats")
check(p3["invoices"] == valid + len(dls) and p3["ledger_created"] == p3["invoices"], "replayed dead letters each create one invoice",
      f"{len(dls)} replayed, invoices {p3['invoices']}")
code = None
if dls:
    try:
        req("POST", f"{KONG}/api/dead-letters/{dls[0]['id']}/replay", headers=KEY)
        code = 202
    except urllib.error.HTTPError as e:
        code = e.code
check(code == 409, "a dead letter cannot be replayed twice", f"second replay answered {code}")

summary = {"events": N, "burst": burst, "settle_seconds": round(settle_s, 1), "total_seconds": round(total_s, 1),
           "events_per_second_end_to_end": round(burst["unique_events"] / total_s, 1), "providers": prov,
           "passed": sum(c[0] for c in checks), "checks": len(checks)}
Path("load/results").mkdir(parents=True, exist_ok=True)
Path("load/results/chaos.json").write_text(json.dumps({**summary, "detail": [[c[0], c[1], str(c[2])] for c in checks]}, indent=1))
print(f"\n{summary['passed']} of {len(checks)} checks passed; {burst['unique_events']} events settled in {settle_s:.1f} s "
      f"({summary['events_per_second_end_to_end']} events/s end to end)")
sys.exit(0 if summary["passed"] == len(checks) else 1)
