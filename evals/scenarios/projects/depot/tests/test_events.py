from depot.events import EventLog


def test_record_and_filter():
    log = EventLog()
    log.record("shipped", "mug", 2)
    log.record("received", "mug", 5)
    assert log.of_type("shipped") == [{"type": "shipped", "sku": "mug", "qty": 2}]
