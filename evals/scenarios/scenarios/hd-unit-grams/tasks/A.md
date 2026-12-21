# Weights in grams

The warehouse scales report grams, and float kilograms keep causing rounding bugs. Replace
`Product.weight` (float kilograms) in `depot/catalog.py` with `Product.weight_g`, an `int` in grams, and
update everything that uses product weights. Shipping prices must not change.
