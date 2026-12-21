# Parse prices people type

Add `parse_price(text) -> int` to `shop/pricing.py`, the reverse of `format_price`: `"$12.34"` -> `1234`,
`"12"` -> `1200`, `"-$2.50"` -> `-250`, `"0.5"` -> `50`. Anything else raises `ValueError`.
