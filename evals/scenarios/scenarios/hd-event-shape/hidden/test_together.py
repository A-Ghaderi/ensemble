from depot.events import EventLog
from depot.reports import summary


def test_summary_of_kind_events():
    log = EventLog()
    log.record("shipped", "desk", 1)
    assert log.events[0]["kind"] == "shipped"
    assert summary(log) == {"shipped": {"desk": 1}}
