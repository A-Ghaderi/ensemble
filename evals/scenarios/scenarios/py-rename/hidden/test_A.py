import shop.users as users


def test_renamed():
    assert users.find_user(1)["name"] == "Ada Lovelace"
    assert users.find_user(99) is None
    assert not hasattr(users, "get_user")
