"""The products we sell."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price_cents: int
    weight: float
    """Shipping weight in kilograms."""


CATALOG = {
    "mug": Product("mug", "Mug", 1200, 0.4),
    "kettle": Product("kettle", "Kettle", 4500, 1.5),
    "rug": Product("rug", "Rug", 15000, 9.0),
    "desk": Product("desk", "Desk", 32000, 28.0),
}


def get(sku: str) -> Product:
    try:
        return CATALOG[sku]
    except KeyError:
        raise KeyError(f"unknown sku {sku!r}") from None
