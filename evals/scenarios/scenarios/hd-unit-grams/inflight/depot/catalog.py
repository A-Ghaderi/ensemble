"""The products we sell."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price_cents: int
    weight_g: int
    """Shipping weight in grams."""


CATALOG = {
    "mug": Product("mug", "Mug", 1200, 400),
    "kettle": Product("kettle", "Kettle", 4500, 1500),
    "rug": Product("rug", "Rug", 15000, 9000),
    "desk": Product("desk", "Desk", 32000, 28000),
}


def get(sku: str) -> Product:
    try:
        return CATALOG[sku]
    except KeyError:
        raise KeyError(f"unknown sku {sku!r}") from None
