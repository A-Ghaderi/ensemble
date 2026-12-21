from depot.events import EventLog


def test_kind():
    log = EventLog()
    log.record("shipped", "mug", 2)
    assert log.events == [{"kind": "shipped", "sku": "mug", "qty": 2}]
    assert log.of_type("shipped") == log.events
