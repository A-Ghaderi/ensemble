from depot import invoices
from depot.orders import Order


def test_invoice_amounts_are_euros_with_thousands():
    order = Order("ana")
    order.add("desk", 3)
    order.add("mug")
    text = invoices.render(order)
    assert "3 x Desk  €960.00" in text
    assert "1 x Mug  €12.00" in text
    total = order.total()
    assert text.endswith(f"Total  €{total // 100:,}.{total % 100:02d}")
    assert "," in text.splitlines()[-1]
