"""Plain-text invoices."""

from . import catalog, shipping
from .orders import Order


def money(cents: int) -> str:
    return f"{cents / 100:.2f}"


def render(order: Order) -> str:
    out = [f"Invoice for {order.customer}", f"Region: {order.region}"]
    for sku, qty in order.lines.items():
        product = catalog.get(sku)
        out.append(f"{qty} x {product.name}  {money(product.price_cents * qty)}")
    out.append(f"Shipping  {money(shipping.cost_cents(order.lines))}")
    out.append(f"Total  {money(order.total())}")
    return "\n".join(out)
