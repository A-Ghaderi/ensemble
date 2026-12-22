package cache

import (
	"sync"
	"time"

	"github.com/acme/shop/billing"
)

type Number interface {
	~int | ~int64 | ~float64
}

type Store interface {
	Get(key string) (billing.Money, bool)
	Reader
}

type Reader interface {
	Keys() []string
}

var (
	mu      sync.Mutex
	entries = map[string]entry{}
)

var hook = func(key string) {
	_ = key
}

type entry struct {
	value   billing.Money
	expires time.Time
}

type Cache struct {
	sync.Mutex
	ttl time.Duration
}

func (*Cache) Reset() {
	mu.Lock()
	defer mu.Unlock()
	entries = map[string]entry{}
}

func Split(s string) (head, tail string, err error) {
	for i, r := range s {
		switch {
		case r == ':':
			return s[:i], s[i+1:], nil
		}
	}
	return s, "", nil
}

func Sum[T Number](xs ...T) T {
	var total T
	for _, x := range xs {
		total += x
	}
	return total
}

func (c *Cache) Put(key string, v billing.Money) {
	go func() {
		hook(key)
	}()
	c.Lock()
	defer c.Unlock()
	entries[key] = entry{value: v, expires: time.Now().Add(c.ttl)}
}
