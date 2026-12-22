from shop.cart import Cart
from shop.receipt import render


def test_the_receipt_rounds_tax_to_the_nearest_cent():
    cart = Cart(user_id=1)
    cart.add("book", 999)
    assert render(cart).endswith("Total  $10.79")
