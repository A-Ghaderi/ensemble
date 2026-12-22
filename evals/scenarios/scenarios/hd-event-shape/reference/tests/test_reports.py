from depot.events import EventLog
from depot.reports import summary


def test_summary():
    log = EventLog()
    log.record("shipped", "mug", 1)
    log.record("shipped", "mug", 2)
    log.record("received", "rug", 1)
    assert summary(log) == {"shipped": {"mug": 3}, "received": {"rug": 1}}
