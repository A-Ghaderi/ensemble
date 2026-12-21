import importlib.util

from shop.receipts import render


def test_renamed():
    assert importlib.util.find_spec("shop.receipt") is None
    assert callable(render)
