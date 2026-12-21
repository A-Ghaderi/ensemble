from depot import catalog
from depot.packing import box_for


def test_boxes_use_grams():
    assert catalog.get("rug").weight_g == 9000
    assert box_for({"mug": 1}) == "small"
    assert box_for({"rug": 1, "mug": 2}) == "medium"
    assert box_for({"desk": 1, "mug": 1}) == "large"
