---
point: review
mode: append
---
- A log line never carries an account id, an owner or an idempotency key; the id of the transfer is enough to investigate. Why: the logs are searchable by the support contractor, and the June audit found customers' keys in them. (unverified) [2026-06]
- A use case is tested against the memory adapter, in `internal/app`. Why: the SQL adapter does not run in CI. (unverified) [2026-05]
