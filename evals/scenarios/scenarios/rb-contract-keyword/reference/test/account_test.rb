require "minitest/autorun"
require "ledger"

class AccountTest < Minitest::Test
  def test_balance
    a = Ledger::Account.new("alice")
    a.deposit(1000, memo: "pay")
    a.withdraw(250, memo: "lunch")
    assert_equal 750, a.balance
  end

  def test_insufficient
    a = Ledger::Account.new("bob")
    assert_raises(Ledger::InsufficientFunds) { a.withdraw(1, memo: "x") }
  end
end
