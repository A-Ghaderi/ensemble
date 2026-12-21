module Ledger
  module Money
    SYMBOLS = { "USD" => "$", "EUR" => "€", "GBP" => "£" }.freeze

    def self.format(cents, currency = "USD")
      symbol = SYMBOLS.fetch(currency) { raise ArgumentError, "unknown currency: #{currency}" }
      sign = cents.negative? ? "-" : ""
      cents = cents.abs
      dollars = (cents / 100).to_s.reverse.scan(/\d{1,3}/).join(",").reverse
      "#{sign}#{symbol}#{dollars}.#{(cents % 100).to_s.rjust(2, '0')}"
    end
  end
end
