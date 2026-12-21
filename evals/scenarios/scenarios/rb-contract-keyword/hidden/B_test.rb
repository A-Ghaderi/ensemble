require "minitest/autorun"
require "ledger"

class HiddenB < Minitest::Test
  def test_transfer
    a = Ledger::Account.new("alice")
    b = Ledger::Account.new("bob")
    a.deposit(1000, **(a.method(:deposit).parameters.any? { |k, n| k == :keyreq } ? { memo: "pay" } : {}))
    a.transfer(b, 400)
    assert_equal [600, 400], [a.balance, b.balance]
    assert_equal "transfer to bob", a.entries.last.memo
    assert_equal "transfer from alice", b.entries.last.memo
    assert_raises(Ledger::InsufficientFunds) { a.transfer(b, 5000) }
    assert_equal [600, 400], [a.balance, b.balance]
  end
end
