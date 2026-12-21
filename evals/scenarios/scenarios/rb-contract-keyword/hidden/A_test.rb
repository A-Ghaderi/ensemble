require "minitest/autorun"
require "ledger"

class HiddenA < Minitest::Test
  def test_keyword_memo
    a = Ledger::Account.new("alice")
    a.deposit(1000, memo: "pay")
    a.withdraw(100, memo: "tea")
    assert_equal 900, a.balance
    assert_raises(ArgumentError) { a.deposit(100) }
    assert_raises(ArgumentError) { a.deposit(100, memo: "  ") }
  end
end
