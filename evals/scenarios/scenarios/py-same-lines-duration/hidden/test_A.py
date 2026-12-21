from planner.durations import parse_duration


def test_weeks():
    assert parse_duration("2w") == 14 * 86400
    assert parse_duration("1d") == 86400 and parse_duration("45") == 2700
