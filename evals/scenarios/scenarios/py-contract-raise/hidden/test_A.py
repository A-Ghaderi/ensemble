import pytest

from shop.users import UserNotFound, get_user


def test_raises():
    assert get_user(1)["name"] == "Ada Lovelace"
    assert issubclass(UserNotFound, KeyError)
    with pytest.raises(UserNotFound):
        get_user(999)
