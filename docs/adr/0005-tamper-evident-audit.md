# 0005. Hash-chained audit log in Postgres

Date: 2026-12-16. Status: accepted.

## Context
Finance and support need to know who did what to which event, and that the history was not edited.

## Decision
`audit_log` rows carry `prev_hash` and `hash = sha256(prev_hash || canonical row)`; appends go through `audit_append()` under an advisory lock so the chain stays linear. The application role has INSERT and SELECT only (no UPDATE, DELETE, TRUNCATE). `audit_verify()` recomputes the chain and returns the first broken row.

## Consequences
- The advisory lock serializes audit writes (fine at hundreds per second; above that, chain per partition).
- A superuser can still rewrite rows and the chain; ship periodic chain heads to write-once storage (S3 Object Lock) to detect that too.
