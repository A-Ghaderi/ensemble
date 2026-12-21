require "minitest/autorun"
require "ledger"

class HiddenTogether < Minitest::Test
  def test_both
    assert_equal "€1,234.56", Ledger::Money.format(123456, "EUR")
    assert_equal "-£1,234.56", Ledger::Money.format(-123456, "GBP")
  end
end
