# A summary of several accounts

Add `Ledger::Report.summary(accounts)` to `lib/ledger/report.rb`: one line per account,
`"<name>: <balance>"` with the balance formatted by `Ledger::Money.format` (`"alice: $7.50"`), then a
last line `"Total: <sum of balances>"`.
