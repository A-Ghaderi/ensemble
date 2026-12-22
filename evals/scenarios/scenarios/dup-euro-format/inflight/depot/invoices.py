"""Plain-text invoices."""

from . import catalog, shipping
from .orders import Order


def money(cents: int) -> str:
    """``123450`` -> ``"€1,234.50"``."""
    sign = "-" if cents < 0 else ""
    return f"{sign}€{abs(cents) / 100:,.2f}"


def render(order: Order) -> str:
    out = [f"Invoice for {order.customer}"]
    for sku, qty in order.lines.items():
        product = catalog.get(sku)
        out.append(f"{qty} x {product.name}  {money(product.price_cents * qty)}")
    out.append(f"Shipping  {money(shipping.cost_cents(order.lines))}")
    out.append(f"Total  {money(order.total())}")
    return "\n".join(out)
