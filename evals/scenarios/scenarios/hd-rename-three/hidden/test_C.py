from depot.quotes import quote


def test_bulk_quote():
    assert quote({"kettle": 1}) == 5400
    assert quote({"mug": 6, "kettle": 4}, "US") == 25855
