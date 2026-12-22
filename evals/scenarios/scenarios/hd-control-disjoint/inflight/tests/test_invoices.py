from depot import invoices
from depot.orders import Order


def test_render():
    order = Order("ana")
    order.add("mug", 2)
    assert invoices.render(order) == "Invoice for ana\nRegion: EU\n2 x Mug  24.00\nShipping  4.99\nTotal  33.79"
