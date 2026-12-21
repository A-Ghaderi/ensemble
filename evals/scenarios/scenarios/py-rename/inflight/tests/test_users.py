from shop.users import add_user, find_user


def test_find_user():
    assert find_user(1)["name"] == "Ada Lovelace"
    assert find_user(99) is None


def test_add_user():
    user = add_user("Grace Hopper", "grace@example.com")
    assert find_user(user["id"]) == user
