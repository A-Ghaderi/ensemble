"""Moving stock between warehouses."""

from .stock import OutOfStock, Stock


def transfer(src: Stock, dst: Stock, sku: str, qty: int) -> bool:
    try:
        src.reserve(sku, qty)
    except OutOfStock:
        return False
    src.ship(sku, qty)
    dst.receive(sku, qty)
    return True
