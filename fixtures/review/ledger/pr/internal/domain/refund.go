package domain

import "time"

// RefundID identifies a refund.
type RefundID string

// Refund is the record of money given back on a transfer. A transfer can have
// several refunds.
type Refund struct {
	ID             RefundID
	TransferID     TransferID
	Amount         Money
	Reason         string
	IdempotencyKey string
	CreatedAt      time.Time
}

// Refundable is what is left to give back once refunded has been given back.
func (t *Transfer) Refundable(refunded Money) (Money, error) {
	return t.Amount.Sub(refunded)
}

// ExecuteRefund gives amount back to the payer of a transfer, or changes
// nothing. left is what the transfer can still give back.
func ExecuteRefund(payer, payee *Account, amount, left Money) error {
	if amount.Cents() > left.Cents() {
		return ErrRefundExceedsTransfer
	}
	return Execute(payee, payer, amount)
}
