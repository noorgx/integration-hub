# 0001. Exactly-once intake: one unique key, one transaction

Date: 2026-12-16. Status: accepted.

## Context
Providers deliver webhooks at least once: retries after timeouts, replays after their own outages. Each event must cause its side effects (customer upsert, invoice) once.

## Options
1. Dedupe in Redis with a TTL: fast, but a lost key or an expired TTL lets a duplicate through.
2. Dedupe only in the workflow engine (workflow id): works for starting work, but loses the event if the engine is down when the webhook arrives.
3. **Inbox table**: primary key (provider, event_id). One INSERT ... ON CONFLICT decides first or duplicate, in the same transaction as the audit entry and a NOTIFY.

## Decision
Option 3, plus option 2 as a second line. The hub answers 200 for the first delivery and 208 for a duplicate, only after the transaction commits; a database error answers 503, so the provider retries and nothing is half-done.

## Consequences
- Webhook intake never depends on Temporal being up.
- Side effects downstream still need idempotency keys (ADR 0003), because activities retry.
