package com.acme.shop.billing;

import com.acme.shop.customers.Customer;
import com.acme.shop.util.*;
import static com.acme.shop.util.Strings.pad;
import java.util.ArrayList;
import java.util.List;

/**
 * Totals are computed in cents. A brace in a comment: { must not count.
 */
@Entity(table = "invoices")
public class Invoice extends Document implements Comparable<Invoice> {
    public static final String PREFIX = "INV";
    private final String id;
    private final Customer customer;
    private final List<Line> lines = new ArrayList<>();
    Status status = Status.DRAFT;

    public enum Status {
        DRAFT, SENT, PAID;

        public boolean isOpen() {
            return this != PAID;
        }
    }

    public record Line(String sku, int quantity, Money price) {
        public Line {
            if (quantity <= 0) {
                throw new IllegalArgumentException("quantity {" + quantity + "}");
            }
        }

        Money total() {
            return price.times(quantity);
        }
    }

    public interface Notifier {
        boolean notify(String to, String id) throws java.io.IOException;

        default String channel() {
            return "email";
        }
    }

    public Invoice(String id, Customer customer) {
        this.id = id;
        this.customer = customer;
    }

    Invoice(String id) {
        this(id, Customer.anonymous());
    }

    public void addLine(Line line) {
        lines.add(line);
    }

    public Money total() {
        Money sum = Money.ZERO;
        for (Line line : lines) {
            sum = sum.plus(line.total());
        }
        return sum;
    }

    private List<String> validate() {
        List<String> problems = new ArrayList<>();
        for (Line line : lines) {
            if (line.quantity() > 1000) {
                problems.add("line " + line.sku() + ": quantity '}'");
            }
        }
        return problems;
    }

    String describe() {
        String template = """
            Invoice {
              id: %s
            }
            """;
        return template.formatted(pad(id, 8));
    }

    public boolean send(
            Notifier notifier,
            String to) throws java.io.IOException {
        if (!validate().isEmpty()) {
            return false;
        }
        status = Status.SENT;
        return notifier.notify(to, id);
    }

    public static <T extends Comparable<T>> List<T> sorted(List<T> items) {
        List<T> copy = new ArrayList<>(items);
        copy.sort(null);
        return copy;
    }

    @Override
    public int compareTo(Invoice other) {
        return id.compareTo(other.id);
    }

    Runnable reminder() {
        return new Runnable() {
            @Override
            public void run() {
                System.out.println(PREFIX + id);
            }
        };
    }

    static class Builder {
        private String id;

        Builder id(String id) {
            this.id = id;
            return this;
        }

        Invoice build() {
            return new Invoice(id);
        }
    }
}
