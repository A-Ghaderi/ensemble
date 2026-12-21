"""Plain-text receipts."""

from __future__ import annotations

from shop.cart import Cart
from shop.pricing import format_price


def render(cart: Cart) -> str:
    lines = [f"{item.quantity} x {item.sku}  {format_price(item.cents * item.quantity)}" for item in cart.items]
    lines.append(f"Subtotal  {format_price(cart.subtotal())}")
    lines.append(f"Total  {format_price(cart.total())}")
    lines.append(f"Items: {sum(item.quantity for item in cart.items)}")
    return "\n".join(lines)
