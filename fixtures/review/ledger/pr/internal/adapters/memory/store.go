// Package memory is the in-memory adapter: local development and tests.
package memory

import (
	"context"
	"maps"
	"sync"

	"example.test/ledger/internal/app"
	"example.test/ledger/internal/domain"
)

// Store implements app.UnitOfWork. A transaction works on a copy that replaces
// the stored state only when it succeeds.
type Store struct {
	mu        sync.Mutex
	accounts  map[domain.AccountID]domain.Account
	transfers map[string]domain.Transfer // by idempotency key
	refunds   map[string]domain.Refund   // by idempotency key
}

func NewStore() *Store {
	return &Store{
		accounts:  map[domain.AccountID]domain.Account{},
		transfers: map[string]domain.Transfer{},
		refunds:   map[string]domain.Refund{},
	}
}

// Seed puts accounts in the store, bypassing the use cases. Tests only.
func (s *Store) Seed(accounts ...domain.Account) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, a := range accounts {
		s.accounts[a.ID] = a
	}
}

func (s *Store) Do(_ context.Context, fn func(tx app.Tx) error) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	work := &tx{accounts: maps.Clone(s.accounts), transfers: maps.Clone(s.transfers), refunds: maps.Clone(s.refunds)}
	if err := fn(work); err != nil {
		return err
	}
	s.accounts, s.transfers, s.refunds = work.accounts, work.transfers, work.refunds
	return nil
}

type tx struct {
	accounts  map[domain.AccountID]domain.Account
	transfers map[string]domain.Transfer
	refunds   map[string]domain.Refund
}

func (t *tx) Accounts() app.AccountRepository   { return accountRepo{t} }
func (t *tx) Transfers() app.TransferRepository { return transferRepo{t} }
func (t *tx) Refunds() app.RefundRepository     { return refundRepo{t} }

type accountRepo struct{ tx *tx }

func (r accountRepo) Get(_ context.Context, id domain.AccountID) (*domain.Account, error) {
	a, ok := r.tx.accounts[id]
	if !ok {
		return nil, domain.ErrAccountNotFound
	}
	return &a, nil
}

func (r accountRepo) Save(_ context.Context, a *domain.Account) error {
	r.tx.accounts[a.ID] = *a
	return nil
}

type transferRepo struct{ tx *tx }

func (r transferRepo) Get(_ context.Context, id domain.TransferID) (*domain.Transfer, error) {
	for _, t := range r.tx.transfers {
		if t.ID == id {
			return &t, nil
		}
	}
	return nil, domain.ErrTransferNotFound
}

func (r transferRepo) FindByIdempotencyKey(_ context.Context, key string) (*domain.Transfer, error) {
	t, ok := r.tx.transfers[key]
	if !ok {
		return nil, nil
	}
	return &t, nil
}

func (r transferRepo) Save(_ context.Context, t *domain.Transfer) error {
	r.tx.transfers[t.IdempotencyKey] = *t
	return nil
}

type refundRepo struct{ tx *tx }

func (r refundRepo) FindByIdempotencyKey(_ context.Context, key string) (*domain.Refund, error) {
	refund, ok := r.tx.refunds[key]
	if !ok {
		return nil, nil
	}
	return &refund, nil
}

func (r refundRepo) Refunded(_ context.Context, t *domain.Transfer) (domain.Money, error) {
	total := domain.Zero(t.Amount.Currency())
	for _, refund := range r.tx.refunds {
		if refund.TransferID != t.ID {
			continue
		}
		next, err := total.Add(refund.Amount)
		if err != nil {
			return domain.Money{}, err
		}
		total = next
	}
	return total, nil
}

func (r refundRepo) Save(_ context.Context, refund *domain.Refund) error {
	r.tx.refunds[refund.IdempotencyKey] = *refund
	return nil
}
