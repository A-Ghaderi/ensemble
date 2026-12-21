"""Plain-text receipts."""

from __future__ import annotations

from shop.cart import Cart
from shop.pricing import format_price
from shop.tax import rate


def render(cart: Cart) -> str:
    lines = [f"{item.quantity} x {item.sku}  {format_price(item.cents * item.quantity)}" for item in cart.items]
    lines.append(f"Subtotal  {format_price(cart.subtotal())}")
    lines.append(f"Tax ({round(rate(cart.region) * 100)}%)  {format_price(cart.tax())}")
    lines.append(f"Total  {format_price(cart.total())}")
    return "\n".join(lines)
