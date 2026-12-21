require "minitest/autorun"
require "ledger"

class AccountTest < Minitest::Test
  def test_balance
    a = Ledger::Account.new("alice")
    a.deposit(1000, "pay")
    a.withdraw(250, "lunch")
    assert_equal 750, a.balance_cents
  end

  def test_insufficient
    a = Ledger::Account.new("bob")
    assert_raises(Ledger::InsufficientFunds) { a.withdraw(1) }
  end
end
