import pytest

from depot import catalog


def test_get():
    assert catalog.get("mug").price_cents == 1200


def test_unknown_sku():
    with pytest.raises(KeyError):
        catalog.get("lamp")
