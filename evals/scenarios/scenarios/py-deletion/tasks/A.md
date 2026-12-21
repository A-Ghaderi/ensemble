# Tidy up `shop/pricing.py`

Two small cleanups in `shop/pricing.py`: `cents_to_dollars` is dead code (nothing calls it), so delete
it; and `price_with_tax` should raise `TypeError` when `cents` isn't an `int` (floats sneak in and give
wrong totals). Add tests.
