import importlib

from shop.cart import Cart


def render(cart):
    name = "shop.receipts" if importlib.util.find_spec("shop.receipts") else "shop.receipt"
    return importlib.import_module(name).render(cart)


def test_items_line():
    cart = Cart(user_id=1)
    cart.add("tea", 500, 2)
    cart.add("mug", 900)
    assert render(cart).splitlines()[-1] == "Items: 3"
