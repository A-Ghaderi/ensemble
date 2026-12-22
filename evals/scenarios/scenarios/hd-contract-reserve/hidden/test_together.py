import pytest

from depot.stock import OutOfStock, Stock
from depot.transfers import transfer


def test_transfer_with_raising_reserve():
    a, b = Stock({"desk": 2}), Stock()
    assert transfer(a, b, "desk", 2) is True
    assert b.available("desk") == 2
    assert transfer(a, b, "desk", 1) is False
    with pytest.raises(OutOfStock):
        a.reserve("desk", 1)
