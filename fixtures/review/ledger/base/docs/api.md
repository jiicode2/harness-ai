# HTTP API

The mobile app and the back office are written from this page.

## Endpoints
| Method | Path | Success |
|---|---|---|
| POST | `/accounts` | 201, the account |
| GET | `/accounts/{id}` | 200, the account |
| POST | `/transfers` | 201, the transfer |
| GET | `/transfers/quote` | 200, the fee |

## Idempotency
`POST /transfers` requires the `Idempotency-Key` header. A replay of the same request answers like the first time: 201 and the first result. A key is scoped to its endpoint.

## Errors
The body is `{"code": …, "message": …}`.

| Status | Code | When | What the clients do |
|---|---|---|---|
| 400 | `invalid_body`, `invalid_amount`, `idempotency_key_required` | the request is malformed | nothing: a bug on their side |
| 404 | `account_not_found` | the account does not exist | show the refusal |
| 409 | `idempotency_conflict` | the key was used for another request | the mobile app draws a new key and sends again, without asking |
| 422 | `rejected` | insufficient funds, frozen account, same account, zero or negative amount, unknown currency, mixed currencies | show the refusal, never send again |
| 500 | `internal` | anything else | send again with the same key |
