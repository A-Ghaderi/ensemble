module Ledger
  # Formatting amounts of money. Amounts are integer cents.
  module Money
    SYMBOLS = { "USD" => "$", "EUR" => "€", "GBP" => "£" }.freeze

    # 1234 -> "$12.34"; format(1234, "EUR") -> "€12.34"
    def self.format(cents, currency = "USD")
      symbol = SYMBOLS.fetch(currency) { raise ArgumentError, "unknown currency: #{currency}" }
      sign = cents.negative? ? "-" : ""
      cents = cents.abs
      "#{sign}#{symbol}#{cents / 100}.#{(cents % 100).to_s.rjust(2, '0')}"
    end
  end
end
