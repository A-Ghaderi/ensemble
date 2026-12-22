"""Plain-text invoices."""

from . import catalog, shipping
from .orders import Order
from .pricing import euros as money


def render(order: Order) -> str:
    out = [f"Invoice for {order.customer}"]
    for sku, qty in order.lines.items():
        product = catalog.get(sku)
        out.append(f"{qty} x {product.name}  {money(product.price_cents * qty)}")
    out.append(f"Shipping  {money(shipping.cost_cents(order.lines))}")
    out.append(f"Total  {money(order.total())}")
    return "\n".join(out)
