import pytest

from depot import invoices
from depot.orders import Order
from depot.stock import Stock


def test_both():
    order = Order("bo")
    order.add("rug")
    assert invoices.render(order).splitlines()[1] == "Region: EU"
    with pytest.raises(ValueError):
        Stock().receive("rug", -1)
