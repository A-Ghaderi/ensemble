package com.acme.shop.orders;

import com.acme.shop.billing.Money;
import java.util.List;
import java.util.Map;

sealed interface Shape permits Circle, Square {
}

public abstract class OrderRepo<T extends Comparable<T>, ID> extends Base<T> {
    private static final Map<String, Integer> COUNTS;

    static {
        COUNTS = new java.util.HashMap<>();
    }

    public enum Op {
        PLUS {
            @Override
            int apply(int a, int b) {
                return a + b;
            }
        },
        MINUS {
            @Override
            int apply(int a, int b) {
                return a - b;
            }
        };

        abstract int apply(int a, int b);
    }

    public static interface Listener {
        static Listener none() {
            return item -> { };
        }

        void changed(Object item);
    }

    @Retry(value = @Backoff(delay = 100))
    public Map<String, List<Integer>> totals(String... keys) {
        Map<String, List<Integer>> out = new java.util.HashMap<>();
        for (String key : keys) {
            out.computeIfAbsent(key, k -> new java.util.ArrayList<>()).add(COUNTS.getOrDefault(key, 0));
        }
        return out;
    }

    int[] values() {
        return new int[] {1, 2, 3};
    }

    protected abstract Money price(T item);

    String label(int code) {
        return switch (code) {
            case 1 -> {
                yield "one";
            }
            default -> "many";
        };
    }

    private void each(List<T> items) {
        items.forEach(item -> {
            System.out.println(item);
        });
    }

    class Cursor {
        int position;

        Cursor next() {
            position++;
            return this;
        }
    }
}
