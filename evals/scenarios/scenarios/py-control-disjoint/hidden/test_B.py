import pytest

from shop.users import add_user, email_domain


def test_domain():
    assert email_domain(1) == "example.com"
    user = add_user("Grace Hopper", "Grace@Navy.MIL")
    assert email_domain(user["id"]) == "navy.mil"
    with pytest.raises(ValueError):
        email_domain(999)
