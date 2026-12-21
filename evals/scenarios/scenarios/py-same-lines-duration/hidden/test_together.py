from planner.durations import parse_duration


def test_both():
    assert parse_duration("1.5w") == round(1.5 * 7 * 86400)
