# Reject bad deliveries

`Stock.receive` in `depot/stock.py` accepts zero and negative quantities, which corrupts stock levels.
Make it raise `ValueError` for a quantity that isn't positive. Add tests.
