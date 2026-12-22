from depot.orders import Order


def test_summary():
    order = Order("Ada")
    order.add("mug", 2)
    order.add("kettle")
    assert order.summary() == "Ada: 3 items, €91.79"
