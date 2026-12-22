from depot.stock import Stock
from depot.transfers import transfer


def test_transfer():
    a, b = Stock({"mug": 5}), Stock()
    assert transfer(a, b, "mug", 3)
    assert (a.available("mug"), b.available("mug")) == (2, 3)
    assert not transfer(a, b, "mug", 3)
    assert (a.available("mug"), b.available("mug")) == (2, 3)
