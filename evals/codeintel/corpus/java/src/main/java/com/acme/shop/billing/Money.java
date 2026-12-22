package com.acme.shop.billing;

public record Money(long cents) {
    public static final Money ZERO = new Money(0);

    public Money plus(Money other) {
        return new Money(cents + other.cents);
    }

    public Money times(int n) {
        return new Money(cents * n);
    }
}
