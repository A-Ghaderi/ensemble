from shop.cart import Cart
from shop.users import email_domain


def test_both():
    cart = Cart(user_id=2)
    cart.add("tea", 500)
    cart.remove("tea")
    assert cart.items == [] and email_domain(2) == "example.org"
