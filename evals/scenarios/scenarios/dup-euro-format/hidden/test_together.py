from depot import invoices
from depot.orders import Order


def test_the_email_and_the_invoice_write_the_total_the_same_way():
    order = Order("Ada")
    order.add("desk", 4)
    order.add("rug")
    on_invoice = invoices.render(order).splitlines()[-1].removeprefix("Total  ")
    in_email = order.summary().rsplit(", ", 1)[1]
    assert on_invoice == in_email
    assert on_invoice.startswith("€") and "," in on_invoice
