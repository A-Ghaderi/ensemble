from depot.quotes import quote


def test_quote():
    assert quote({"mug": 2}) == 2880
    assert quote({"mug": 10}) == 13680
