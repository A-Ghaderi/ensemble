from depot import invoices, pricing
from depot.orders import Order
from depot.quotes import quote


def test_all_three():
    assert not hasattr(pricing, "apply_discount")
    order = Order("ana", discount=15)
    order.add("rug")
    assert "Discount 15%  -22.50" in invoices.render(order)
    assert quote({"mug": 12}) == 16416
