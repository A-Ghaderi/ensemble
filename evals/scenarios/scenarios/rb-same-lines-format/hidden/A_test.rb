require "minitest/autorun"
require "ledger"

class HiddenA < Minitest::Test
  def test_currencies
    assert_equal "€12.34", Ledger::Money.format(1234, "EUR")
    assert_equal "£12.34", Ledger::Money.format(1234, "GBP")
    assert_equal "$12.34", Ledger::Money.format(1234)
    assert_raises(ArgumentError) { Ledger::Money.format(1234, "XYZ") }
  end
end
