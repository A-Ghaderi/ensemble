# Tax rates get their own module

Tax rules are about to grow. Move them out of `shop/pricing.py` into a new module `shop/tax.py`:
`TAX_RATES`, `DEFAULT_REGION`, and a new `rate(region) -> float` that raises `ValueError` for an unknown
region. `shop.pricing` must stop defining or re-exporting `TAX_RATES` and `DEFAULT_REGION`, so there is
one place to change a rate. Update everything that used them, and the tests.
