from depot import invoices
from depot.orders import Order


def test_render():
    order = Order("ana")
    order.add("mug", 2)
    assert invoices.render(order) == "Invoice for ana\n2 x Mug  €24.00\nShipping  €4.99\nTotal  €33.79"


def test_thousands():
    assert invoices.money(123450) == "€1,234.50"
