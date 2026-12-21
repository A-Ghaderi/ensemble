module Ledger
  # Formatting amounts of money. Amounts are integer cents.
  module Money
    # 1234 -> "$12.34"
    def self.format(cents)
      sign = cents.negative? ? "-" : ""
      cents = cents.abs
      "#{sign}$#{cents / 100}.#{(cents % 100).to_s.rjust(2, '0')}"
    end

    def self.parse(text)
      found = text.strip.match(/\A(-?)\$?(\d+)(?:\.(\d{1,2}))?\z/)
      raise ArgumentError, "not an amount: #{text.inspect}" unless found

      cents = found[2].to_i * 100 + (found[3] || "0").ljust(2, "0").to_i
      found[1].empty? ? cents : -cents
    end
  end
end
