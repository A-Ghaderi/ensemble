from depot.orders import Order
from depot.stock import Stock


def test_total():
    order = Order("ana")
    order.add("mug", 2)
    assert order.subtotal() == 2400
    assert order.total() == 2880 + 499


def test_discount():
    order = Order("ana", region="US", discount=10)
    order.add("kettle")
    assert order.total() == 4374 + 499


def test_place_all_or_nothing():
    stock = Stock({"mug": 5, "rug": 0})
    order = Order("ana")
    order.add("mug", 2)
    order.add("rug", 1)
    assert not order.place(stock)
    assert stock.available("mug") == 5
    order.lines.pop("rug")
    assert order.place(stock)
    assert stock.available("mug") == 3
