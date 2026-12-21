module Ledger
  class InsufficientFunds < StandardError; end

  class Account
    Entry = Struct.new(:cents, :memo)

    attr_reader :name, :entries

    def initialize(name)
      @name = name
      @entries = []
    end

    def deposit(cents, memo:)
      check(cents, memo)
      @entries << Entry.new(cents, memo)
    end

    def withdraw(cents, memo:)
      check(cents, memo)
      raise InsufficientFunds, "#{name} has #{balance} cents" if cents > balance

      @entries << Entry.new(-cents, memo)
    end

    def transfer(to, cents)
      withdraw(cents, memo: "transfer to #{to.name}")
      to.deposit(cents, memo: "transfer from #{name}")
    end

    def balance
      @entries.sum(&:cents)
    end

    private

    def check(cents, memo)
      raise ArgumentError, "amount must be positive" unless cents.positive?
      raise ArgumentError, "a memo is required" if memo.to_s.strip.empty?
    end
  end
end
