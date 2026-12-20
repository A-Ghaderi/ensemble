import ensemble.humanize as humanize
from ensemble.humanize import relative

NOW = 1_700_000_000.0


def test_past_and_future():
    assert relative(NOW - 240, NOW) == "4m ago"
    assert relative(NOW - 3 * 3600, NOW) == "3h ago"
    assert relative(NOW - 2 * 86400, NOW) == "2d ago"
    assert relative(NOW - 10, NOW) == "just now"
    assert relative(NOW + 240, NOW) == "in 4m"
    assert relative(NOW + 3 * 3600, NOW) == "in 3h"


def test_never():
    assert relative(None, NOW) == "never"
    assert relative(0, NOW) == "never"


def test_ago_is_gone():
    assert not hasattr(humanize, "ago")
