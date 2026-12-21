require "minitest/autorun"
require "ledger"

class HiddenA < Minitest::Test
  def test_renamed
    a = Ledger::Account.new("alice")
    a.deposit(1000)
    assert_equal 1000, a.balance_cents
    refute a.respond_to?(:balance)
  end
end
