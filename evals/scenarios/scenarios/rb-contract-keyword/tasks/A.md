# Every entry needs a memo

Entries without a memo make statements useless. Change `deposit` and `withdraw` in
`lib/ledger/account.rb` to take the memo as a required keyword argument, `deposit(cents, memo:)` and
`withdraw(cents, memo:)`; an empty or blank memo raises `ArgumentError`. Update the callers and tests.
