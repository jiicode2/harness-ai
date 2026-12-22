//go:build integration

package postgres

import (
	"context"
	"database/sql"
	"errors"
	"os"
	"testing"
	"time"

	"example.test/ledger/internal/app"
	"example.test/ledger/internal/domain"
)

// Runs against DATABASE_URL: `make test-integration`. Needs a migrated database.
func TestAccountRoundTrip(t *testing.T) {
	db, err := sql.Open("pgx", os.Getenv("DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	store := NewStore(db)
	a, _ := domain.OpenAccount("it-1", "integration", "EUR")
	err = store.Do(context.Background(), func(tx app.Tx) error { return tx.Accounts().Save(context.Background(), a) })
	if err != nil {
		t.Fatal(err)
	}
}

func TestRefundRoundTrip(t *testing.T) {
	db, err := sql.Open("pgx", os.Getenv("DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	ctx, now := context.Background(), time.Now().UTC()
	amount, _ := domain.NewMoney(300, "EUR")
	part, _ := domain.NewMoney(100, "EUR")
	rollback := errors.New("nothing is kept")
	err = NewStore(db).Do(ctx, func(tx app.Tx) error {
		payer, _ := domain.OpenAccount("it-payer", "integration", "EUR")
		payee, _ := domain.OpenAccount("it-payee", "integration", "EUR")
		transfer := &domain.Transfer{ID: "it-t1", From: payer.ID, To: payee.ID, Amount: amount, IdempotencyKey: "it-k1", CreatedAt: now}
		refund := &domain.Refund{ID: "it-r1", TransferID: transfer.ID, Amount: part, Reason: "damaged", IdempotencyKey: "it-k2", CreatedAt: now}
		if err := errors.Join(tx.Accounts().Save(ctx, payer), tx.Accounts().Save(ctx, payee),
			tx.Transfers().Save(ctx, transfer), tx.Refunds().Save(ctx, refund)); err != nil {
			return err
		}
		stored, err := tx.Transfers().Get(ctx, transfer.ID)
		if err != nil {
			return err
		}
		if refunded, err := tx.Refunds().Refunded(ctx, stored); err != nil || refunded != part {
			t.Errorf("refunded %s, want %s (%v)", refunded, part, err)
		}
		found, err := tx.Refunds().FindByIdempotencyKey(ctx, refund.IdempotencyKey)
		if err != nil {
			return err
		}
		if found == nil || found.ID != refund.ID || found.Amount != refund.Amount {
			t.Errorf("found %+v, want %+v", found, refund)
		}
		return rollback
	})
	if !errors.Is(err, rollback) {
		t.Fatal(err)
	}
}
