# Remove items from a cart

Add `Cart.remove(sku, quantity=None)` to `shop/cart.py`: it removes that many of the item (all of it
when `quantity` is `None`, or when it would go to zero or below). Removing a sku that isn't in the cart
raises `KeyError`.
