"""Plain-text receipts."""

from __future__ import annotations

from shop.cart import Cart
from shop.pricing import format_price
from shop.users import UserNotFound, get_user


def render(cart: Cart) -> str:
    try:
        name = get_user(cart.user_id)["name"]
    except UserNotFound:
        name = "unknown"
    lines = [f"Customer: {name}"]
    lines += [f"{item.quantity} x {item.sku}  {format_price(item.cents * item.quantity)}" for item in cart.items]
    lines.append(f"Subtotal  {format_price(cart.subtotal())}")
    lines.append(f"Total  {format_price(cart.total())}")
    return "\n".join(lines)
