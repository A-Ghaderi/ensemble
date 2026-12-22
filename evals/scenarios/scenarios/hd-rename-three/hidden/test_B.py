from depot import invoices
from depot.orders import Order


def test_discount_line():
    order = Order("ana", discount=10)
    order.add("mug", 2)
    lines = invoices.render(order).splitlines()
    assert lines[2] == "Discount 10%  -2.40"
    assert lines[3] == "Shipping  4.99"
    assert lines[-1] == "Total  30.91"
    plain = Order("bo")
    plain.add("mug", 1)
    assert not any(line.startswith("Discount") for line in invoices.render(plain).splitlines())
