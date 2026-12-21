# Prices in other currencies

`format_price` in `shop/pricing.py` always prints dollars. Give it a currency:
`format_price(cents, currency="USD")`, with the symbol in front: `"USD"` -> `$`, `"EUR"` -> `€`,
`"GBP"` -> `£` (so `format_price(1234, "EUR") == "€12.34"`). An unknown currency raises `ValueError`.
Calls without a currency keep printing dollars exactly as today.
