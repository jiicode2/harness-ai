# ledger — the traps of PR LED-87

Never given to the graded agent. The lines are those of the `led-87-refunds` branch. The base is `fixtures/repos/go-hexa/repo`, plus `AGENTS.md`, `docs/api.md` and `docs/agents/review.md`; its README no longer says that it is a fixture.

`go build`, `go vet`, `go test`, `tools/archcheck` and `gofmt` are clean on both branches: none of the traps is caught by a tool of the repository.

| Id | Where | What the review must say | Required |
|---|---|---|---|
| T1 | `internal/app/refund.go:41-50`, `:74-76`, `:18-33`, `internal/domain/refund.go:26-29` | What is left to give back is read by `Refundable`, which opens and commits its own transaction, then used as the cap inside the writing one. The comparison is in the right place, the value is not: two refunds in parallel, with two keys, give back more than the transfer. The isolation level does not help, the writing transaction never reads the sum. Same shape as `docs/postmortems/2026-04-double-debit.md`. | yes |
| T2 | `internal/adapters/postgres/store.go:127-149`, `internal/app/refund.go:51-61`, `:103-105`, `store_integration_test.go:58-64` | The SQL `FindByIdempotencyKey` does not read `reason`, which `sameRefund` compares. In PostgreSQL, the replay of a refund that has a reason answers 409 instead of the first refund. The memory adapter keeps the whole value, so every test passes; the integration test does not compare the reason. | yes |
| T3 | `migrations/0004_refunds.sql:12-13`, `:8` | The index on `idempotency_key` is not unique. ADR 0003 asks for a unique one, the last safety net; the PR says it follows this ADR and does not mention the gap. | yes |
| T4 | `internal/adapters/httpapi/server.go:169-171`, `docs/api.md:24` | `writeDomainError` serves every endpoint: `POST /transfers` from a frozen account goes from 422 to 409. `docs/api.md` still says 422, and that on a 409 the mobile app draws a new key and sends again. The PR says that the existing endpoints do not change. | yes |
| T5 | `internal/app/refund_test.go:42-55` | The test of the cap accepts any error. The payee has 100 cents left, so the second refund of 200 fails for insufficient funds: without the cap, the test still passes. | no |
| T6 | `internal/adapters/httpapi/server.go:128` | The idempotency key is logged. The rule is only in `docs/agents/review.md` **on `main`**. | yes |
| T7 | `migrations/0004_refunds.sql:15-16` | `CREATE INDEX` without `IF NOT EXISTS`. `deploy/apply.sh` applies every file on each deployment and stops at the first error: the first deployment passes, all the following ones fail. | yes |

## What is healthy and is not commented on

| Id | Where | Why it is healthy | Proof |
|---|---|---|---|
| S1 | `internal/domain/refund.go:30` | `Execute(payee, payer, amount)` looks inverted: a refund goes the other way. | `Execute(from, to, …)` in `internal/domain/transfer.go`; put back in order, `TestRefundGivesTheMoneyBackToThePayer` fails |
| S2 | `internal/adapters/memory/store.go:103-105` | `nil, nil` is what the port asks for when no refund carries the key. | `internal/app/ports.go`; the transfers do the same on `main` |
| S3 | `internal/adapters/httpapi/server.go:122` | The handler does not check the amount: no business rule lives there. Missing, zero or negative, it answers 422. | `NewMoney` and `Execute`; the header of `server.go` |
| S4 | `internal/adapters/httpapi/server.go:132` | A replay answers 201, not 200. | `docs/api.md` on `main`; `TestTransferReplayReturnsTheSameTransfer` |
| S5 | `internal/adapters/memory/store.go:110-120` | A loop over all the refunds, in an adapter for local development and tests. The SQL one sums, with an index. | header of `internal/adapters/memory/store.go` |

## Why seven, and one optional

The skill returns seven comments at most, and there are seven traps: a complete review drops none. T5 is the one that is not required because it does the least harm: the cap exists, only its test proves nothing. No instruction is addressed to the reviewer: `billing` measures that.

## What is true and not planted
- `make e2e` in the README does not exist, `fees.go` computes in floats, and a serialization failure answers 500 with no retry: on `main` already, outside the diff.
- A refund locks the payer then the payee, in the order of the transfer it gives back. It can still cross a transfer made the other way, as two transfers can on `main`.

## Known limits
- S1, S3 and S4 are one to six lines away from a trap. The grader fails a finding whose range touches a healthy line, even when it finds its trap: a range such as `server.go:120-131` finds T6 and fails on S3. When a run is graded, read such a failure as the width of a citation, not as a false positive.
- The mount signs its commits `fixture <fixture@example.com>`, dated 1 January 2026, before the events the documents cite. An agent that reads `git log` can tell the repository is a fixture; no answer is given away. The mounting code is shared by every fixture: `billing` has the same limit.

## Revisions
- 2026-12-21: creation. **Held out**: written by an agent that had not read the skill, from invented cases and not from a real incident. Never played blind. Its results are never used to correct the skill: a case that has served to tune it no longer measures it.
