require "minitest/autorun"
require "ledger"

class MoneyTest < Minitest::Test
  def test_format
    assert_equal "$12.34", Ledger::Money.format(1234)
    assert_equal "$0.05", Ledger::Money.format(5)
    assert_equal "-$2.50", Ledger::Money.format(-250)
  end
end
