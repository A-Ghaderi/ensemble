require_relative "money"

module Ledger
  module Report
    def self.statement(account)
      lines = account.entries.map { |e| "#{Money.format(e.cents)}  #{e.memo}".rstrip }
      lines << "Balance  #{Money.format(account.balance_cents)}"
      lines.join("\n")
    end

    def self.summary(accounts)
      lines = accounts.map { |a| "#{a.name}: #{Money.format(a.balance_cents)}" }
      lines << "Total: #{Money.format(accounts.sum(&:balance_cents))}"
      lines.join("\n")
    end
  end
end
