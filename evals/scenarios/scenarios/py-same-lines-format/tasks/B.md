# Thousands separators in prices

Big amounts are hard to read: `format_price(123456)` in `shop/pricing.py` prints `$1234.56`. Make it
print `$1,234.56` (and `-$1,234.56` for negative amounts). Small amounts don't change (`$0.05`).
