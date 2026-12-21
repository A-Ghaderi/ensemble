from shop.cart import Cart
from shop.receipts import render


def test_render():
    cart = Cart(user_id=1)
    cart.add("tea", 500, 2)
    text = render(cart)
    assert "2 x tea  $10.00" in text
    assert text.endswith("Total  $10.80")
