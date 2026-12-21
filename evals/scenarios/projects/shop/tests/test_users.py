from shop.users import add_user, get_user


def test_get_user():
    assert get_user(1)["name"] == "Ada Lovelace"
    assert get_user(99) is None


def test_add_user():
    user = add_user("Grace Hopper", "grace@example.com")
    assert get_user(user["id"]) == user
