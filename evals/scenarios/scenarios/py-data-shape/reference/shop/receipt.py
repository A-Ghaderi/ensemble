"""Plain-text receipts."""

from __future__ import annotations

from shop.cart import Cart
from shop.pricing import format_price
from shop.users import full_name, get_user


def render(cart: Cart) -> str:
    user = get_user(cart.user_id)
    lines = [f"Customer: {full_name(user) if user else 'unknown'}"]
    lines += [f"{item.quantity} x {item.sku}  {format_price(item.cents * item.quantity)}" for item in cart.items]
    lines.append(f"Subtotal  {format_price(cart.subtotal())}")
    lines.append(f"Total  {format_price(cart.total())}")
    return "\n".join(lines)
