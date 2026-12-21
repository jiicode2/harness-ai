-- LED-87: a transfer can be given back in one or several refunds.
CREATE TABLE IF NOT EXISTS refunds (
    id              TEXT PRIMARY KEY,
    transfer_id     TEXT        NOT NULL REFERENCES transfers (id),
    amount_cents    BIGINT      NOT NULL CHECK (amount_cents > 0),
    currency        CHAR(3)     NOT NULL,
    reason          TEXT        NOT NULL DEFAULT '',
    idempotency_key TEXT        NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL
);

-- Lookup of a replayed request.
CREATE INDEX IF NOT EXISTS refunds_idempotency_key_idx ON refunds (idempotency_key);

-- Sum of what was already given back on a transfer.
CREATE INDEX refunds_transfer_id_idx ON refunds (transfer_id);
