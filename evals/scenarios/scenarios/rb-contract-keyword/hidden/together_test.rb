require "minitest/autorun"
require "ledger"

class HiddenTogether < Minitest::Test
  def test_transfer_with_required_memos
    a = Ledger::Account.new("alice")
    b = Ledger::Account.new("bob")
    a.deposit(500, memo: "pay")
    a.transfer(b, 200)
    assert_equal [300, 200], [a.balance, b.balance]
    assert_raises(ArgumentError) { a.deposit(100) }
  end
end
