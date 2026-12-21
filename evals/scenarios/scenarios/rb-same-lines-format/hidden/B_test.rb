require "minitest/autorun"
require "ledger"

class HiddenB < Minitest::Test
  def test_thousands
    assert_equal "$1,234.56", Ledger::Money.format(123456)
    assert_equal "-$1,234.56", Ledger::Money.format(-123456)
    assert_equal "$1,000,000.00", Ledger::Money.format(100000000)
    assert_equal "$0.05", Ledger::Money.format(5)
  end
end
