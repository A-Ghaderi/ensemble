from shop.users import add_user, full_name, get_user


def test_get_user():
    assert full_name(get_user(1)) == "Ada Lovelace"
    assert get_user(99) is None


def test_add_user():
    user = add_user("Grace", "Hopper", "grace@example.com")
    assert get_user(user["id"]) == user
