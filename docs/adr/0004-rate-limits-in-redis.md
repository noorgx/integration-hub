# 0004. Rate limits as shared token buckets in Redis

Date: 2026-12-16. Status: accepted.

## Context
Providers publish rate limits (the CRM: 50 requests/s). With several connector replicas and hundreds of concurrent activities, local limits overshoot.

## Decision
One token bucket per provider in Redis, updated by an atomic Lua script, set slightly under the provider's limit. A connector waits up to 2 s for a token, then returns 429 with Retry-After to the workflow, which waits in Temporal (no thread held). Kong limits callers at the edge with the same Redis.

## Consequences
- If Redis is down, connectors fail open and the provider's own 429s still protect it.
