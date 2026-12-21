require "minitest/autorun"
require "ledger"

class HiddenB < Minitest::Test
  def test_parse
    assert_equal 1234, Ledger::Money.parse("$12.34")
    assert_equal 1200, Ledger::Money.parse("12")
    assert_equal(-250, Ledger::Money.parse("-$2.50"))
    ["", "abc", "$1.234"].each { |bad| assert_raises(ArgumentError) { Ledger::Money.parse(bad) } }
  end
end
