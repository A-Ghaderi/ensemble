from depot.packing import box_for


def test_boxes():
    assert box_for({"mug": 5}) == "small"
    assert box_for({"kettle": 2}) == "medium"
    assert box_for({"rug": 3}) == "large"
    assert box_for({"desk": 2}) == "freight"
