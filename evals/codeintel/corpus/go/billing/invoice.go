package billing

import (
	"context"
	"fmt"
	"net/http"
	"strings"

	"github.com/acme/shop/internal/store"
)

// Totals are computed in cents. A brace in a comment: { must not count.
const DefaultCurrency = "EUR"

const (
	StatusDraft = "draft"
	StatusSent  = "sent"
)

var ErrEmpty = fmt.Errorf("invoice has no lines")

type Status string

type Line struct {
	SKU      string
	Quantity int
	Price    Money
}

type Invoice struct {
	ID     string
	Lines  []Line
	Status Status
	store  *store.Store
}

type Notifier interface {
	Notify(ctx context.Context, to string, id string) error
	Close() error
}

type HandlerFunc func(w http.ResponseWriter, r *http.Request)

func New(id string, s *store.Store) *Invoice {
	return &Invoice{ID: id, Status: StatusDraft, store: s}
}

func (inv *Invoice) AddLine(l Line) {
	inv.Lines = append(inv.Lines, l)
}

func (inv Invoice) Total() Money {
	total := Money{}
	for _, l := range inv.Lines {
		total = total.Add(Money{Cents: l.Price.Cents * int64(l.Quantity)})
	}
	return total
}

func (inv *Invoice) validate() []string {
	var problems []string
	for _, l := range inv.Lines {
		if l.Quantity <= 0 {
			problems = append(problems, fmt.Sprintf("line %s: quantity {%d}", l.SKU, l.Quantity))
		}
	}
	return problems
}

func (inv *Invoice) Send(
	ctx context.Context,
	n Notifier,
	to string,
) error {
	if len(inv.validate()) > 0 {
		return ErrEmpty
	}
	inv.Status = StatusSent
	return n.Notify(ctx, to, inv.ID)
}

func Format(m Money, currency string) string {
	template := `{{.Currency}} {{.Amount}}`
	r := strings.NewReplacer("{{.Currency}}", currency, "{{.Amount}}", fmt.Sprint(m.Cents/100))
	return r.Replace(template)
}

func Map[T any, U any](xs []T, f func(T) U) []U {
	out := make([]U, 0, len(xs))
	for _, x := range xs {
		out = append(out, f(x))
	}
	return out
}

type List[T any] struct {
	items []T
}

func (l *List[T]) Push(v T) {
	l.items = append(l.items, v)
}

func Handler(s *store.Store) HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		inv := New(r.URL.Query().Get("id"), s)
		fmt.Fprintf(w, "{\"total\": %d}", inv.Total().Cents)
	}
}

func init() {
	_ = DefaultCurrency
}
