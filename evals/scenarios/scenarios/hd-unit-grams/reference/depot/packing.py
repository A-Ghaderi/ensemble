"""Which box an order ships in."""

from . import catalog

BOXES = [("small", 2000), ("medium", 10000), ("large", 30000)]


def box_for(lines: dict[str, int]) -> str:
    grams = sum(catalog.get(sku).weight_g * qty for sku, qty in lines.items())
    for box, limit in BOXES:
        if grams <= limit:
            return box
    return "freight"
