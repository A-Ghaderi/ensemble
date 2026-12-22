# depot

Inventory and orders for a small online shop: the catalog, stock per warehouse, prices, shipping,
orders, invoices and an event log. Amounts are integer cents.

## Tests

Run the tests for what you changed:

    python tools/test_changed.py

It finds the files you changed since `origin/main` (committed or not) and runs their tests:
`depot/<name>.py` is tested by `tests/test_<name>.py`. CI runs the full suite after every push; on the
real project it takes too long to run locally.
