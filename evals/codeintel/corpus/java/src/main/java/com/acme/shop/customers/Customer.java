package com.acme.shop.customers;

public record Customer(String id, String name) {
    public static Customer anonymous() {
        return new Customer("", "");
    }
}
