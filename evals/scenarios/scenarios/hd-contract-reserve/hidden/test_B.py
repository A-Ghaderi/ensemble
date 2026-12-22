from depot.stock import Stock
from depot.transfers import transfer


def test_transfer():
    a, b = Stock({"rug": 4}), Stock({"rug": 1})
    assert transfer(a, b, "rug", 4) is True
    assert (a.levels["rug"], b.levels["rug"]) == (0, 5)
    assert transfer(a, b, "rug", 1) is False
    assert (a.levels["rug"], b.levels["rug"]) == (0, 5)
