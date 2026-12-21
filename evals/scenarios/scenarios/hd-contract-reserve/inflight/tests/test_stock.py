import pytest

from depot.stock import OutOfStock, Stock


def test_reserve_and_ship():
    stock = Stock({"mug": 5})
    stock.reserve("mug", 3)
    assert stock.available("mug") == 2
    stock.ship("mug", 3)
    assert stock.levels["mug"] == 2


def test_reserve_too_many():
    stock = Stock({"mug": 1})
    with pytest.raises(OutOfStock):
        stock.reserve("mug", 2)
    assert stock.available("mug") == 1


def test_reserve_needs_a_positive_quantity():
    with pytest.raises(ValueError):
        Stock({"mug": 1}).reserve("mug", 0)


def test_release_and_receive():
    stock = Stock({"mug": 2})
    stock.reserve("mug", 2)
    stock.release("mug", 1)
    stock.receive("mug", 3)
    assert stock.available("mug") == 4
