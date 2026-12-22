from depot.events import EventLog
from depot.reports import summary


def test_summary():
    log = EventLog()
    assert summary(log) == {}
    log.record("received", "mug", 5)
    log.record("received", "rug", 1)
    log.record("shipped", "mug", 3)
    log.record("received", "mug", 2)
    assert summary(log) == {"received": {"mug": 7, "rug": 1}, "shipped": {"mug": 3}}
