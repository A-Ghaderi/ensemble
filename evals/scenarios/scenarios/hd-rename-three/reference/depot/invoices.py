"""Plain-text invoices."""

from . import catalog, pricing, shipping
from .orders import Order


def money(cents: int) -> str:
    return f"{cents / 100:.2f}"


def render(order: Order) -> str:
    out = [f"Invoice for {order.customer}"]
    for sku, qty in order.lines.items():
        product = catalog.get(sku)
        out.append(f"{qty} x {product.name}  {money(product.price_cents * qty)}")
    if order.discount:
        off = order.subtotal() - pricing.discounted(order.subtotal(), order.discount)
        out.append(f"Discount {order.discount}%  -{money(off)}")
    out.append(f"Shipping  {money(shipping.cost_cents(order.lines))}")
    out.append(f"Total  {money(order.total())}")
    return "\n".join(out)
