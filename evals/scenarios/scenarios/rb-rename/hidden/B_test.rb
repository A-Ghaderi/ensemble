require "minitest/autorun"
require "ledger"

class HiddenB < Minitest::Test
  def test_summary
    a = Ledger::Account.new("alice")
    a.deposit(750)
    b = Ledger::Account.new("bob")
    b.deposit(250)
    assert_equal "alice: $7.50\nbob: $2.50\nTotal: $10.00", Ledger::Report.summary([a, b])
  end
end
