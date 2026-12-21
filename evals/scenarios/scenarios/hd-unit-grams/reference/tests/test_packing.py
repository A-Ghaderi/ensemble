from depot.packing import box_for


def test_box_for():
    assert box_for({"mug": 2}) == "small"
    assert box_for({"rug": 1}) == "medium"
    assert box_for({"desk": 1}) == "large"
    assert box_for({"desk": 1, "kettle": 2}) == "freight"
