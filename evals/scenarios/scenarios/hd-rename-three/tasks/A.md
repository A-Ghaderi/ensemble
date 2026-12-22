# Rename `apply_discount`

`pricing.apply_discount` in `depot/pricing.py` reads as if it changed something in place. Rename it to
`discounted` (same arguments, same result) and update every use. Don't keep the old name around.
