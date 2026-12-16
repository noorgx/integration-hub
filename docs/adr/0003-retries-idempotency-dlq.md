# 0003. Retries in Temporal, idempotency at the provider, a dead-letter queue for the rest

Date: 2026-12-16. Status: accepted.

## Context
Outside APIs fail in three ways: temporarily (5xx, timeouts), on purpose (429 with Retry-After) and permanently (validation). The worst case is ambiguous: the provider did the work but the answer was lost.

## Decision
- Activities map connector answers to Temporal: 502 retry with backoff (1 s doubling to 30 s, 8 attempts); 429 retry after exactly the Retry-After delay (`nextRetryDelay`); 422 non-retryable.
- Every write to a provider carries an idempotency key derived from the event (`payflow:<event id>`), the same on every retry and on a replay. The ledger simulator answers 500 after creating 3% of invoices to prove this.
- Exhausted or permanent failures go to `dead_letters` (one open entry per event) with the reason. An operator replays after the cause is fixed; a replay reuses the key, so no double invoice.

## Consequences
- A provider without idempotency keys needs a read-before-write check in its connector instead.
