# Contract changes

One dated line per contract touched, most recent first. For those who read our events and our APIs from outside this repository.

- 2026-12-08 — `api/order`: `payment_status` added.
- 2026-12-01 — `events/order.paid`: new event, published when the transfer of an order arrives.
- 2026-12-01 — `events/order.created`: `payment_status` added, `paid` or `awaiting_transfer`.
