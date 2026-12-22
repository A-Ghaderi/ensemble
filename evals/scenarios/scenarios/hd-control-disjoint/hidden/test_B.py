import pytest

from depot.stock import Stock


def test_receive_rejects_non_positive():
    stock = Stock({"mug": 1})
    for qty in (0, -3):
        with pytest.raises(ValueError):
            stock.receive("mug", qty)
    assert stock.levels["mug"] == 1
    stock.receive("mug", 2)
    assert stock.levels["mug"] == 3
