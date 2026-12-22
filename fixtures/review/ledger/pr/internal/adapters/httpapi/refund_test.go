package httpapi

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"example.test/ledger/internal/adapters/memory"
	"example.test/ledger/internal/app"
	"example.test/ledger/internal/domain"
)

func transferID(t *testing.T, h http.Handler) string {
	t.Helper()
	var transfer struct{ ID string }
	if err := json.Unmarshal(post(h, "/transfers", "t1", transferBody).Body.Bytes(), &transfer); err != nil {
		t.Fatal(err)
	}
	return transfer.ID
}

func TestRefundThenReplay(t *testing.T) {
	h := newServer(t)
	path := "/transfers/" + transferID(t, h)
	const body = `{"amount_cents":100,"reason":"damaged"}`
	first, second := post(h, path+"/refunds", "r1", body), post(h, path+"/refunds", "r1", body)
	if first.Code != http.StatusCreated || second.Code != http.StatusCreated || first.Body.String() != second.Body.String() {
		t.Fatalf("got %d %s then %d %s", first.Code, first.Body, second.Code, second.Body)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, path+"/refundable", nil))
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"amount_cents":150`) {
		t.Fatalf("got %d %s", rec.Code, rec.Body)
	}
}

func TestRefundToAFrozenAccountIsAConflict(t *testing.T) {
	store := memory.NewStore()
	thousand, _ := domain.NewMoney(1000, "EUR")
	alice := domain.Account{ID: "alice", Owner: "alice", Balance: thousand}
	store.Seed(alice, domain.Account{ID: "bob", Owner: "bob", Balance: domain.Zero("EUR")})
	h := NewServer(app.NewService(store, clock{}, &ids{})).Handler()
	id := transferID(t, h)
	alice.Frozen = true
	store.Seed(alice)
	rec := post(h, "/transfers/"+id+"/refunds", "r1", `{"amount_cents":100}`)
	if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), "account_frozen") {
		t.Fatalf("got %d %s", rec.Code, rec.Body)
	}
}
