require "minitest/autorun"
require "ledger"

class ReportTest < Minitest::Test
  def test_statement
    a = Ledger::Account.new("alice")
    a.deposit(1000, memo: "pay")
    a.withdraw(250, memo: "lunch")
    assert_equal "$10.00  pay\n-$2.50  lunch\nBalance  $7.50", Ledger::Report.statement(a)
  end
end
