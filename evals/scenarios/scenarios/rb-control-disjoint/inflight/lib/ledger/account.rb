module Ledger
  class InsufficientFunds < StandardError; end

  # An account: a name and a list of entries (positive deposits, negative withdrawals).
  class Account
    Entry = Struct.new(:cents, :memo)

    attr_reader :name, :entries

    def initialize(name)
      @name = name
      @entries = []
    end

    def deposit(cents, memo = "")
      raise ArgumentError, "amount must be positive" unless cents.positive?

      @entries << Entry.new(cents, memo)
    end

    def withdraw(cents, memo = "")
      raise ArgumentError, "amount must be positive" unless cents.positive?
      raise InsufficientFunds, "#{name} has #{balance} cents" if cents > balance

      @entries << Entry.new(-cents, memo)
    end

    def history(limit = 5)
      raise ArgumentError, "limit must be at least 1" if limit < 1

      @entries.last(limit).reverse
    end

    def balance
      @entries.sum(&:cents)
    end
  end
end
