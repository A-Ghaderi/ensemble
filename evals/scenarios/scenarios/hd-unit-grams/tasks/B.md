# Choose a box

Add `depot/packing.py` with `box_for(lines: dict[str, int]) -> str`: the smallest box that holds an
order's lines (`{sku: quantity}`), by the products' weights in the catalog: `"small"` up to 2 kg,
`"medium"` up to 10 kg, `"large"` up to 30 kg, and `"freight"` above that. Add tests.
