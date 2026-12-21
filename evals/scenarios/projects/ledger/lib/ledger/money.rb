module Ledger
  # Formatting amounts of money. Amounts are integer cents.
  module Money
    # 1234 -> "$12.34"
    def self.format(cents)
      sign = cents.negative? ? "-" : ""
      cents = cents.abs
      "#{sign}$#{cents / 100}.#{(cents % 100).to_s.rjust(2, '0')}"
    end
  end
end
