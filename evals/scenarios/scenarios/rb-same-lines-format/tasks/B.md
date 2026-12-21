# Thousands separators

Big amounts are hard to read: `Ledger::Money.format(123456)` in `lib/ledger/money.rb` prints
`$1234.56`. Make it print `$1,234.56` (and `-$1,234.56` for negative amounts). Small amounts don't change.
