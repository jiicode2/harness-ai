# ledger — instructions for agents

Ledger service: accounts, transfers, fee quotes. Go, standard library, hexagonal architecture, PostgreSQL in staging and in production.

## What changes → what to run
| If you touch… | Run… |
|---|---|
| any Go file | `go vet ./... && go test ./...` |
| an import | `go run ./tools/archcheck` |
| `internal/adapters/postgres/` | `make test-integration`, on a migrated database of your own |

## Rules
- Dependencies point inwards: adapters, then `internal/app`, then `internal/domain` (`docs/adr/0001-hexagonal-architecture.md`). Enforced by: `tools/archcheck`. [2025-09]
- An amount is a `domain.Money`, in integer cents (`docs/adr/0002-amounts-in-cents.md`). (unverified) [2025-09]
- An endpoint that changes a balance follows `docs/adr/0003-idempotency-key.md`. Why: 37 accounts debited twice in April 2026. (unverified) [2026-04]
- The API and `docs/api.md` change together. Why: the mobile app and the back office are written from that page. (unverified) [2026-05]

## Forbidden
- `make reset-db` on a database that is not yours. Why: two days of QA datasets lost (`docs/operations.md`). [2026-02]
