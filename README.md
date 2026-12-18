# Integration hub: durable API and webhook platform

Showcase project. One hub between a company's systems and outside APIs. The payment, CRM and accounting providers are simulators (generic names, no real brands) that misbehave on purpose. Runs locally on Docker; the AWS deploy is Terraform.

- **Exactly-once webhooks:** signature and replay-window checks; one inbox row per provider event; duplicates get 208 and create no work.
- **Durable workflows:** Temporal, started from a transactional outbox.
- **Idempotency:** every provider write carries a key that survives retries and replays.
- **Rate limits:** shared token buckets in Redis; the provider's Retry-After is honored exactly.
- **Dead-letter queue:** permanent or exhausted failures go there, and replay is safe.
- **Outbound webhooks and audit:** signed, with durable backoff; a hash-chained log detects edits.

![Operator view](docs/screenshots/01-operator.png)

## Results

Chaos test, 5,000 payment events. The providers fail on purpose throughout: 10% duplicate deliveries, CRM 429 and 503 errors, ledger 500s, and some invoices created but answered with 500.

| Check | Result |
|---|---|
| Deliveries received | 5,501 (501 duplicates): **5,000 answered 200, 501 answered 208**, no new work for duplicates |
| Inbox rows | **5,000 of 5,000**, every one started a workflow (outbox drained) |
| Invoices | **4,916 for 4,916 valid payments, 0 created twice** |
| Ambiguous failures (created, then 500) | 156, all absorbed by the idempotency key (156 idempotent hits) |
| Provider errors retried | CRM 340 x 429 and 267 x 503, ledger 451 x 500 |
| Dead letters | **exactly the 84 invalid payments** (unsupported currency), 1 attempt each |
| Replay after the ledger added the currency | 84 replays, **84 invoices**, second replay of one rejected (409) |
| Outbound webhooks | **4,916 of 4,916** delivered, 1,262 failed attempts retried with backoff |
| Audit chain | 22,362 entries intact; a forged row detected at its sequence number |
| Intake | 5,501 signed deliveries in 30 s (about 183/s from one sender) |
| End to end | 5,000 events in 177 s (24/s, paced by the CRM's 50 requests/s limit) |
| Tests | 12/12 chaos checks; 6 workflow tests (time skipping); 4 signature tests; clippy clean |

Temporal ran 10,186 workflows (payments plus deliveries), 0 failed.

Rerun 2026-12-18 on clean volumes: 12 of 12 checks, 5,000 events settled in 201 s, 106 invalid payments dead-lettered and replayed into 106 invoices.

## What testing found

- **Temporal's SQLite capped everything**: median intake-to-settle was 68 s, with workflow tasks waiting 2 to 15 s at idle CPU. A sync-write test showed 6 ms per fsync on the Docker disk. WAL with `synchronous=normal` brought 200 events from over 2 minutes to about 20 s. Production uses Temporal Cloud.
- **Default worker pollers left tasks queued**; autoscaling pollers and a 5,000-workflow cache, then 3 worker replicas once one Node process hit 100% of a core.
- **An earlier test run replayed this run's dead letters** (shared prefix, still running in the background); caught by the dead-letter count, the run was discarded and redone on a clean slate.
- **Audit hashes depended on the session time zone** (`timestamptz::text`); hashed as epoch microseconds instead.
- **A rerun on the old volumes failed 1 of 12 checks**: a subscription left from an earlier run kept signing with its old secret, its 4,904 deliveries were dead-lettered (401), and they filled the 200 rows the dead-letter list returns, so the replay step found none. `chaos.py` now refuses to start on leftover rows.
- **Temporal's image cannot write to a fresh volume** as its default user; the dev server runs as root.

## How it works

1. **Kong** (DB-less) routes `/webhooks` to the hub, checks the operator key on `/api`, rate-limits in Redis, adds request ids.
2. **hub** (Rust, axum) verifies `t=<ts>,v1=<HMAC-SHA256>` within 5 minutes, then in one transaction: `INSERT ... ON CONFLICT` on `(provider, event_id)`, an audit entry, `NOTIFY`. First delivery 200, duplicate 208, database error 503 (the provider retries).
3. **dispatcher** (TypeScript, Temporal client) starts `paymentSync` with workflow id `provider:event_id` and `REJECT_DUPLICATE`; a 5 s sweep covers anything missed. Temporal has no official Rust SDK, so this is the one TypeScript piece in the intake path.
4. **worker** runs `paymentSync`: CRM upsert, then ledger invoice with `Idempotency-Key: payflow:<event>`, then a `deliverWebhook` child per subscriber.
5. **connectors** (Rust) hold one token bucket per provider in Redis (atomic Lua), turn 429 into Retry-After, 5xx into retryable, 4xx into permanent.
6. Failures: transient ones retry (1 s doubling to 30 s, 8 attempts); 429 waits exactly Retry-After; 422 goes straight to `dead_letters`. An operator replays after the fix; the same keys mean no double invoice.

Contract: `contracts/openapi.yaml` (OpenAPI 3.1).

## Screenshots

<!-- gallery:screenshots:start -->
5 screenshots from local runs (showcase, not client data).

<table>
<tr><td width="50%" valign="top"><a href="docs/screenshots/01-operator.png"><img src="docs/screenshots/01-operator.png" alt="Operator view"></a><br><sub>Operator view</sub></td><td width="50%" valign="top"><a href="docs/screenshots/02-temporal-workflows.png"><img src="docs/screenshots/02-temporal-workflows.png" alt="Temporal workflows: 10,186 run (payments plus deliveries), 0 failed"></a><br><sub>Temporal workflows: 10,186 run (payments plus deliveries), 0 failed</sub></td></tr>
<tr><td width="50%" valign="top"><a href="docs/screenshots/03-temporal-history.png"><img src="docs/screenshots/03-temporal-history.png" alt="Workflow history: createInvoice failed twice on injected ledger 500s, then succeeded on attempt 3 with the same key"></a><br><sub>Workflow history: createInvoice failed twice on injected ledger 500s, then succeeded on attempt 3 with the same key</sub></td><td width="50%" valign="top"><a href="docs/screenshots/04-chaos-run.png"><img src="docs/screenshots/04-chaos-run.png" alt="Chaos run on clean volumes: 12 of 12 checks, 5,000 events settled in 201 s, 106 dead letters replayed once each"></a><br><sub>Chaos run on clean volumes: 12 of 12 checks, 5,000 events settled in 201 s, 106 dead letters replayed once each</sub></td></tr>
<tr><td width="50%" valign="top"><a href="docs/screenshots/05-operator-after-replay.png"><img src="docs/screenshots/05-operator-after-replay.png" alt="Operator view after the run: 5,000 done, 0 dead, 5,000 outbound delivered, audit chain intact"></a><br><sub>Operator view after the run: 5,000 done, 0 dead, 5,000 outbound delivered, audit chain intact</sub></td></tr>
</table>
<!-- gallery:screenshots:end -->

## Architecture

<!-- gallery:architecture:start -->
Nine draw.io diagrams; source in `docs/diagrams/architecture.drawio`. Click for full size.

<table>
<tr><td width="33%" valign="top"><a href="docs/diagrams/1-context.png"><img src="docs/diagrams/1-context.png" alt="1. System context"></a><br><sub>1. System context</sub></td><td width="33%" valign="top"><a href="docs/diagrams/2-containers.png"><img src="docs/diagrams/2-containers.png" alt="2. Containers"></a><br><sub>2. Containers</sub></td><td width="33%" valign="top"><a href="docs/diagrams/3-deployment.png"><img src="docs/diagrams/3-deployment.png" alt="3. Deployment"></a><br><sub>3. Deployment</sub></td></tr>
<tr><td width="33%" valign="top"><a href="docs/diagrams/4-data-flow.png"><img src="docs/diagrams/4-data-flow.png" alt="4. Data flow"></a><br><sub>4. Data flow</sub></td><td width="33%" valign="top"><a href="docs/diagrams/5-sequence.png"><img src="docs/diagrams/5-sequence.png" alt="5. Sequence"></a><br><sub>5. Sequence</sub></td><td width="33%" valign="top"><a href="docs/diagrams/6-use-cases.png"><img src="docs/diagrams/6-use-cases.png" alt="6. Use cases"></a><br><sub>6. Use cases</sub></td></tr>
<tr><td width="33%" valign="top"><a href="docs/diagrams/7-modules.png"><img src="docs/diagrams/7-modules.png" alt="7. Modules"></a><br><sub>7. Modules</sub></td><td width="33%" valign="top"><a href="docs/diagrams/8-data-model.png"><img src="docs/diagrams/8-data-model.png" alt="8. Data model"></a><br><sub>8. Data model</sub></td><td width="33%" valign="top"><a href="docs/diagrams/9-state-machines.png"><img src="docs/diagrams/9-state-machines.png" alt="9. State machines"></a><br><sub>9. State machines</sub></td></tr>
</table>
<!-- gallery:architecture:end -->

## Run it

Needs Docker.

```bash
docker compose up -d --build          # Postgres, Redis, Temporal, Kong, hub, connectors, worker x3, dispatcher, simulators
python scripts/chaos.py 5000          # burst, wait, check exactly-once, tamper test, replay
docker compose down -v                # before the next run: chaos.py refuses a database with rows left over
```

- Operator page: http://localhost:8000/admin (key: `operator-lab-only-key`, lab only)
- Temporal UI: http://localhost:8233
- Tests:
  - Rust: `cargo test` in `rust/` (signatures)
  - workflows: `npm test` in `workflows/` (Temporal time-skipping server)

## Cloud version

`deploy/terraform`:
- VPC over 2 AZs, with ECS Fargate (ARM64) in private subnets: Kong x2, hub x2, connectors x2, worker x2, dispatcher x1.
- An ALB (HTTPS, TLS 1.3) whose source ranges are limited to the providers' published egress.
- RDS PostgreSQL 17 Multi-AZ, and ElastiCache Redis with TLS.
- Secrets Manager, ECR with scan on push, CloudWatch.
- A Temporal Cloud namespace with mTLS.

| AWS (eu-west-1, list prices) | Per month |
|---|---|
| ECS Fargate ARM64: 5.25 vCPU, 10.5 GB across 9 tasks | about USD 150 |
| RDS PostgreSQL db.r6g.large Multi-AZ, 100 GB gp3 | about USD 405 |
| ElastiCache Redis t4g.small x 2 | about USD 50 |
| ALB, NAT gateway | about USD 80 |
| Temporal Cloud (about 10 actions per payment, 1M payments/month) | about USD 250 |
| CloudWatch, Secrets Manager, ECR | about USD 30 |
| **Total** | **about USD 965** |

## Decisions

<!-- gallery:decisions:start -->
- [0001. Exactly-once intake: one unique key, one transaction](docs/adr/0001-exactly-once-intake.md)
- [0002. Workflows start from an outbox, not from the request](docs/adr/0002-outbox-dispatcher.md)
- [0003. Retries in Temporal, idempotency at the provider, a dead-letter queue for the rest](docs/adr/0003-retries-idempotency-dlq.md)
- [0004. Rate limits as shared token buckets in Redis](docs/adr/0004-rate-limits-in-redis.md)
- [0005. Hash-chained audit log in Postgres](docs/adr/0005-tamper-evident-audit.md)
<!-- gallery:decisions:end -->

## Limits

- Not deployed: Terraform validates; `apply` needs an AWS account and a Temporal Cloud API key.
- Subscriber secrets are stored in plain text so they can sign; production encrypts them (KMS) and rotates.
- A superuser can rewrite the whole audit chain; ship chain heads to write-once storage (S3 Object Lock) to catch that.
- CI is committed but has not run (GitHub Actions billing).
