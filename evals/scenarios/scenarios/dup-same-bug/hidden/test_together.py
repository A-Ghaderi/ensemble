from shop.cart import Cart
from shop.pricing import price_with_tax


def test_every_region_rounds_to_the_nearest_cent():
    assert price_with_tax(999) == 1079
    assert price_with_tax(999, "EU") == 1199
    assert price_with_tax(1000) == 1080
    cart = Cart(user_id=1, region="UK")
    cart.add("tea", 333, 3)
    assert cart.total() == 1199
