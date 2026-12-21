# ledger

A small accounts library: money formatting, accounts with deposits and withdrawals, and statements.
Amounts are integer cents.

    ruby -Ilib -e 'Dir["test/*_test.rb"].sort.each { |f| require "./#{f}" }'
