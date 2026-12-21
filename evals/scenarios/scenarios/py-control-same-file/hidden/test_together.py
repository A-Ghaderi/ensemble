from shop.pricing import discount, format_price, parse_price


def test_both():
    assert format_price(discount(parse_price("$20.00"), 25)) == "$15.00"
