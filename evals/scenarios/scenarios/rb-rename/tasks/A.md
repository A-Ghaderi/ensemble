# Rename `Account#balance` to `Account#balance_cents`

People keep reading `balance` as dollars. Rename `Ledger::Account#balance` (in
`lib/ledger/account.rb`) to `balance_cents` everywhere, code and tests. Don't keep `balance` as an
alias: we're removing it so new code can't keep using it.
