require "minitest/autorun"
require "ledger"

class HiddenTogether < Minitest::Test
  def test_both
    a = Ledger::Account.new("bob")
    a.deposit(Ledger::Money.parse("$3.00"))
    assert_equal [300], a.history(1).map(&:cents)
  end
end
