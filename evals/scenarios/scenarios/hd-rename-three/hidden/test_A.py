from depot import pricing
from depot.orders import Order


def test_renamed():
    assert not hasattr(pricing, "apply_discount")
    assert pricing.discounted(1000, 15) == 850
    order = Order("ana", region="US", discount=10)
    order.add("kettle")
    assert order.total() == 4374 + 499
