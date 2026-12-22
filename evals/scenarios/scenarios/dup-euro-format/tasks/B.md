# Order summaries

Add `Order.summary() -> str` to `depot/orders.py` for the confirmation email:
`"Ada: 3 items, €1,234.50"`. That is the customer, the number of items (the sum of the quantities;
`1 item` for one) and the order's total (`Order.total()`) in euros with a thousands separator, written
exactly the way invoices write amounts. Add tests.
