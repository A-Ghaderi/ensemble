require_relative "money"

module Ledger
  # Plain-text statements.
  module Report
    def self.statement(account)
      lines = account.entries.map { |e| "#{Money.format(e.cents)}  #{e.memo}".rstrip }
      lines << "Balance  #{Money.format(account.balance_cents)}"
      lines.join("\n")
    end
  end
end
