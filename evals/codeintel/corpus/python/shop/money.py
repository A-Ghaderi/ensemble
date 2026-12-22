class Money:
    def __init__(self, cents: int) -> None:
        self.cents = cents


def add(a: Money, b: Money) -> Money:
    return Money(a.cents + b.cents)
