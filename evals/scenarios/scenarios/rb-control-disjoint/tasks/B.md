# Parse amounts people type

Add `Ledger::Money.parse(text)` to `lib/ledger/money.rb`, the reverse of `format`: `"$12.34"` -> `1234`,
`"12"` -> `1200`, `"-$2.50"` -> `-250`. Anything else raises `ArgumentError`.
