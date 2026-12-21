# Move stock between warehouses

Add `depot/transfers.py` with `transfer(src: Stock, dst: Stock, sku: str, qty: int) -> bool`: move
*qty* of *sku* from warehouse `src` to warehouse `dst`, using `Stock`'s methods (reserve it in `src`,
ship it from there, receive it in `dst`). If `src` doesn't have enough, move nothing and return
`False`; otherwise return `True`. Add tests.
