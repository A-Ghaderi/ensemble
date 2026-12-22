from depot.orders import Order


def test_summary_counts_items_and_shows_the_total_in_euros():
    order = Order("Ada")
    order.add("desk", 3)
    order.add("mug", 2)
    total = order.total()
    assert order.summary() == f"Ada: 5 items, €{total // 100:,}.{total % 100:02d}"


def test_one_item():
    order = Order("Bo")
    order.add("mug")
    assert order.summary().startswith("Bo: 1 item, €")
