import pytest

from depot.orders import Order
from depot.stock import OutOfStock, Stock


def test_reserve_raises():
    assert issubclass(OutOfStock, ValueError)
    stock = Stock({"mug": 1})
    with pytest.raises(OutOfStock):
        stock.reserve("mug", 2)
    assert stock.available("mug") == 1
    assert stock.reserve("mug", 1) is None
    order = Order("ana")
    order.add("kettle", 1)
    order.add("mug", 1)
    assert not order.place(Stock({"kettle": 1}))
    shelf = Stock({"kettle": 1, "mug": 1})
    assert order.place(shelf)
    assert shelf.available("mug") == 0
