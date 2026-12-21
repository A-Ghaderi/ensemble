# Out of stock should be loud

`Stock.reserve` in `depot/stock.py` returns `False` when there isn't enough stock, and callers keep
forgetting to check it. Make it raise a new `OutOfStock` exception (defined in `depot/stock.py`, a
subclass of `ValueError`) instead, and return nothing. Update its callers: `Order.place` must still
reserve all lines or none, and still return `False` when something is out of stock.
