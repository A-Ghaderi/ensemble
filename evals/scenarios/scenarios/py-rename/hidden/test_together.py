import shop.users as users
from shop.cart import Cart


def test_both():
    assert not hasattr(users, "get_user")
    assert Cart(user_id=2).owner_name() == "Alan Turing"
    assert Cart(user_id=99).owner_name() == "guest"
