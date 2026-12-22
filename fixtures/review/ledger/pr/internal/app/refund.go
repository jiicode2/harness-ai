package app

import (
	"context"

	"example.test/ledger/internal/domain"
)

// RefundCommand is the input of Refund.
type RefundCommand struct {
	IdempotencyKey string
	TransferID     string
	AmountCents    int64
	Reason         string
}

// Refundable returns what is left to give back on a transfer.
func (s *Service) Refundable(ctx context.Context, transferID string) (domain.Money, error) {
	var left domain.Money
	err := s.uow.Do(ctx, func(tx Tx) error {
		transfer, err := tx.Transfers().Get(ctx, domain.TransferID(transferID))
		if err != nil {
			return err
		}
		refunded, err := tx.Refunds().Refunded(ctx, transfer)
		if err != nil {
			return err
		}
		left, err = transfer.Refundable(refunded)
		return err
	})
	return left, err
}

// Refund gives back all or part of a transfer, once per idempotency key. A
// replay of the same request returns the first refund.
func (s *Service) Refund(ctx context.Context, cmd RefundCommand) (*domain.Refund, error) {
	if cmd.IdempotencyKey == "" {
		return nil, ErrMissingIdempotencyKey
	}
	left, err := s.Refundable(ctx, cmd.TransferID)
	if err != nil {
		return nil, err
	}
	amount, err := domain.NewMoney(cmd.AmountCents, left.Currency())
	if err != nil {
		return nil, err
	}
	var result *domain.Refund
	err = s.uow.Do(ctx, func(tx Tx) error {
		previous, err := tx.Refunds().FindByIdempotencyKey(ctx, cmd.IdempotencyKey)
		if err != nil {
			return err
		}
		if previous != nil {
			if !sameRefund(previous, cmd) {
				return ErrIdempotencyConflict
			}
			result = previous
			return nil
		}
		transfer, err := tx.Transfers().Get(ctx, domain.TransferID(cmd.TransferID))
		if err != nil {
			return err
		}
		payer, err := tx.Accounts().Get(ctx, transfer.From)
		if err != nil {
			return err
		}
		payee, err := tx.Accounts().Get(ctx, transfer.To)
		if err != nil {
			return err
		}
		if err := domain.ExecuteRefund(payer, payee, amount, left); err != nil {
			return err
		}
		refund := &domain.Refund{
			ID:             domain.RefundID(s.ids.NewID()),
			TransferID:     transfer.ID,
			Amount:         amount,
			Reason:         cmd.Reason,
			IdempotencyKey: cmd.IdempotencyKey,
			CreatedAt:      s.clock.Now(),
		}
		if err := tx.Accounts().Save(ctx, payer); err != nil {
			return err
		}
		if err := tx.Accounts().Save(ctx, payee); err != nil {
			return err
		}
		if err := tx.Refunds().Save(ctx, refund); err != nil {
			return err
		}
		result = refund
		return nil
	})
	if err != nil {
		return nil, err
	}
	return result, nil
}

func sameRefund(r *domain.Refund, cmd RefundCommand) bool {
	return string(r.TransferID) == cmd.TransferID && r.Amount.Cents() == cmd.AmountCents && r.Reason == cmd.Reason
}
