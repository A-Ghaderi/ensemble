import pytest

from shop.users import UserNotFound, add_user, get_user


def test_get_user():
    assert get_user(1)["name"] == "Ada Lovelace"
    with pytest.raises(UserNotFound):
        get_user(99)


def test_add_user():
    user = add_user("Grace Hopper", "grace@example.com")
    assert get_user(user["id"]) == user
