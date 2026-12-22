package billing

type Money struct {
	Cents int64
}

func (m Money) Add(o Money) Money {
	return Money{Cents: m.Cents + o.Cents}
}
