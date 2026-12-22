package com.acme.shop.util;

public final class Strings {
    public static String pad(String s, int n) {
        return String.format("%-" + n + "s", s);
    }
}
