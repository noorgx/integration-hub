# 0002. Workflows start from an outbox, not from the request

Date: 2026-12-16. Status: accepted.

## Context
Temporal has no official Rust SDK. And starting a workflow inside the webhook request couples intake latency and availability to the workflow engine.

## Decision
The Rust hub commits the inbox row and `NOTIFY inbox`. A small TypeScript dispatcher (official client) listens, starts `paymentSync` with workflow id `provider:event_id` and `REJECT_DUPLICATE`, and marks the row started. A sweep every 5 s starts anything missed (dispatcher restart, Temporal outage). Operator replays use the same path through a `commands` table.

## Consequences
- An already-started error is treated as success, so repeated starts are harmless.
- One more process to run; the sweep bounds the delay after a failure to 5 s.
