require "minitest/autorun"
require "ledger"

class HiddenTogether < Minitest::Test
  def test_both
    a = Ledger::Account.new("carol")
    a.deposit(100)
    refute a.respond_to?(:balance)
    assert_equal "carol: $1.00\nTotal: $1.00", Ledger::Report.summary([a])
  end
end
