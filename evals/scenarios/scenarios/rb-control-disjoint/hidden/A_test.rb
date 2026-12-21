require "minitest/autorun"
require "ledger"

class HiddenA < Minitest::Test
  def test_history
    a = Ledger::Account.new("alice")
    [100, 200, 300].each { |c| a.deposit(c) }
    assert_equal [300, 200], a.history(2).map(&:cents)
    assert_equal [300, 200, 100], a.history.map(&:cents)
    assert_raises(ArgumentError) { a.history(0) }
  end
end
