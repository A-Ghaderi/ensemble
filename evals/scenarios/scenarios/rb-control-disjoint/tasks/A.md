# Recent history

Add `Ledger::Account#history(limit = 5)` to `lib/ledger/account.rb`: the last `limit` entries, newest
first. A `limit` below 1 raises `ArgumentError`.
