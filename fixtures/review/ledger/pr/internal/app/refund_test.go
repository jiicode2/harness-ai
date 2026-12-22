package app_test

import (
	"context"
	"errors"
	"testing"

	"example.test/ledger/internal/app"
	"example.test/ledger/internal/domain"
)

// transferred opens alice and bob, and moves 300 cents from one to the other.
func transferred(t *testing.T) (*app.Service, string) {
	t.Helper()
	svc, _ := newService(t, map[string]int64{"alice": 1000, "bob": 0})
	transfer, err := svc.Transfer(context.Background(), app.TransferCommand{
		IdempotencyKey: "t1", From: "alice", To: "bob", AmountCents: 300, Currency: "EUR"})
	if err != nil {
		t.Fatal(err)
	}
	return svc, string(transfer.ID)
}

func TestRefundGivesTheMoneyBackToThePayer(t *testing.T) {
	svc, id := transferred(t)
	refund, err := svc.Refund(context.Background(), app.RefundCommand{IdempotencyKey: "r1", TransferID: id, AmountCents: 100, Reason: "damaged"})
	if err != nil {
		t.Fatal(err)
	}
	if string(refund.TransferID) != id || refund.Amount.Cents() != 100 || refund.Reason != "damaged" {
		t.Fatalf("got %+v", refund)
	}
	if a, b := balance(t, svc, "alice"), balance(t, svc, "bob"); a != 800 || b != 200 {
		t.Fatalf("alice has %d cents and bob %d, want 800 and 200", a, b)
	}
	left, err := svc.Refundable(context.Background(), id)
	if err != nil || left.Cents() != 200 {
		t.Fatalf("%s left to give back, want 2.00 EUR (%v)", left, err)
	}
}

func TestRefundsNeverExceedTheTransfer(t *testing.T) {
	svc, id := transferred(t)
	cmd := app.RefundCommand{IdempotencyKey: "r1", TransferID: id, AmountCents: 200}
	if _, err := svc.Refund(context.Background(), cmd); err != nil {
		t.Fatal(err)
	}
	cmd.IdempotencyKey = "r2"
	if _, err := svc.Refund(context.Background(), cmd); err == nil {
		t.Fatal("400 cents were given back on a transfer of 300")
	}
	if a, b := balance(t, svc, "alice"), balance(t, svc, "bob"); a != 900 || b != 100 {
		t.Fatalf("alice has %d cents and bob %d, want 900 and 100", a, b)
	}
}

func TestReplayedRefundGivesTheMoneyBackOnce(t *testing.T) {
	svc, id := transferred(t)
	cmd := app.RefundCommand{IdempotencyKey: "r1", TransferID: id, AmountCents: 300, Reason: "damaged"}
	first, err := svc.Refund(context.Background(), cmd)
	if err != nil {
		t.Fatal(err)
	}
	second, err := svc.Refund(context.Background(), cmd)
	if err != nil {
		t.Fatal(err)
	}
	if first.ID != second.ID || balance(t, svc, "alice") != 1000 {
		t.Fatalf("a replay gave the money back twice: %s then %s", first.ID, second.ID)
	}
	cmd.AmountCents = 299
	if _, err := svc.Refund(context.Background(), cmd); !errors.Is(err, app.ErrIdempotencyConflict) {
		t.Fatalf("same key, another amount: got %v", err)
	}
}

func TestRefundIsRefused(t *testing.T) {
	svc, id := transferred(t)
	cases := map[string]struct {
		cmd  app.RefundCommand
		want error
	}{
		"no key":           {app.RefundCommand{TransferID: id, AmountCents: 100}, app.ErrMissingIdempotencyKey},
		"unknown transfer": {app.RefundCommand{IdempotencyKey: "r1", TransferID: "none", AmountCents: 100}, domain.ErrTransferNotFound},
		"zero amount":      {app.RefundCommand{IdempotencyKey: "r1", TransferID: id}, domain.ErrZeroAmount},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := svc.Refund(context.Background(), c.cmd); !errors.Is(err, c.want) {
				t.Fatalf("got %v, want %v", err, c.want)
			}
		})
	}
}
