# Transfers between accounts

Add `Ledger::Account#transfer(to, cents)` to `lib/ledger/account.rb`: it withdraws from this account and
deposits into `to`, with the memos `"transfer to <to.name>"` and `"transfer from <name>"`. If this
account doesn't have enough money, it raises `Ledger::InsufficientFunds` and neither account changes.
