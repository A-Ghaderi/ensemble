from shop.users import add_user, full_name, get_user


def test_names():
    ada = get_user(1)
    assert ada["first_name"] == "Ada" and ada["last_name"] == "Lovelace" and "name" not in ada
    assert full_name(ada) == "Ada Lovelace"
    grace = add_user("Grace", "Hopper", "grace@example.com")
    assert full_name(get_user(grace["id"])) == "Grace Hopper"
