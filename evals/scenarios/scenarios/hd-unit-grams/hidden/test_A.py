from depot import catalog, shipping


def test_grams():
    assert catalog.get("mug").weight_g == 400
    assert catalog.get("desk").weight_g == 28000
    assert not hasattr(catalog.get("mug"), "weight")
    assert shipping.cost_cents({"mug": 2}) == 499
    assert shipping.cost_cents({"rug": 1}) == 899
    assert shipping.cost_cents({"desk": 1}) == 2699
