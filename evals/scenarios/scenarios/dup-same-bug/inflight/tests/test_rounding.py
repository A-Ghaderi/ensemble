from shop.cart import Cart
from shop.receipt import render


def test_a_9_99_item_with_us_tax_is_10_79():
    cart = Cart(user_id=1)
    cart.add("book", 999)
    assert render(cart).endswith("Total  $10.79")
