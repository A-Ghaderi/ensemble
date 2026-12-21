from depot import invoices
from depot.orders import Order


def test_region_line():
    order = Order("ana", region="US")
    order.add("mug")
    assert invoices.render(order).splitlines()[:2] == ["Invoice for ana", "Region: US"]
