from shop.cart import Cart


def test_owner_name():
    assert Cart(user_id=1).owner_name() == "Ada Lovelace"
    assert Cart(user_id=99).owner_name() == "guest"
