# Amounts in other currencies

`Ledger::Money.format` in `lib/ledger/money.rb` always prints dollars. Give it a currency:
`format(cents, currency = "USD")`, with the symbol in front: `"USD"` -> `$`, `"EUR"` -> `€`, `"GBP"` -> `£`
(`format(1234, "EUR") == "€12.34"`). An unknown currency raises `ArgumentError`. Calls without a
currency print dollars exactly as today.
