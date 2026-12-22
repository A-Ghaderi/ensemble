from depot import shipping


def test_parcel_weight():
    assert shipping.parcel_weight({"mug": 2, "kettle": 1}) == 2.3


def test_cost_by_weight():
    assert shipping.cost_cents({}) == 0
    assert shipping.cost_cents({"mug": 2}) == 499
    assert shipping.cost_cents({"rug": 1}) == 899
    assert shipping.cost_cents({"desk": 1}) == 899 + 1800
