"""Stock levels in one warehouse."""


class OutOfStock(ValueError):
    """Not enough of a product to reserve."""


class Stock:
    def __init__(self, levels: dict[str, int] | None = None) -> None:
        self.levels = dict(levels or {})
        self.reserved: dict[str, int] = {}

    def available(self, sku: str) -> int:
        return self.levels.get(sku, 0) - self.reserved.get(sku, 0)

    def reserve(self, sku: str, qty: int) -> None:
        """Hold *qty* of *sku* for an order. Raises OutOfStock, holding nothing, if there isn't enough."""
        if qty <= 0:
            raise ValueError("quantity must be positive")
        if self.available(sku) < qty:
            raise OutOfStock(f"only {self.available(sku)} of {sku!r} available")
        self.reserved[sku] = self.reserved.get(sku, 0) + qty

    def release(self, sku: str, qty: int) -> None:
        """Stop holding *qty* of *sku*."""
        self.reserved[sku] = max(0, self.reserved.get(sku, 0) - qty)

    def ship(self, sku: str, qty: int) -> None:
        """Send *qty* reserved items out of the warehouse."""
        if self.reserved.get(sku, 0) < qty:
            raise ValueError(f"only {self.reserved.get(sku, 0)} of {sku!r} reserved")
        self.reserved[sku] -= qty
        self.levels[sku] -= qty

    def receive(self, sku: str, qty: int) -> None:
        self.levels[sku] = self.levels.get(sku, 0) + qty
