# Show the discount on invoices

When an order has a discount, `invoices.render` in `depot/invoices.py` should show it as its own line
before the shipping line: `Discount 10%  -2.40` (the amount taken off the goods, before tax). Use the
helpers in `depot/pricing.py` for the discount, as `Order` does. Add tests.
