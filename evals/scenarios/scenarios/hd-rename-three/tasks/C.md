# Bulk quotes

Add `depot/quotes.py` with `quote(lines: dict[str, int], region: str = "EU") -> int`: the price in cents
of the goods in `lines` (`{sku: quantity}`), with 5% off when there are 10 or more items in all, then
tax for the region. No shipping. Use the helpers in `depot/pricing.py` for the discount and tax. Add
tests.
