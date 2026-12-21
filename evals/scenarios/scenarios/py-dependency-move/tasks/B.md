# Show the tax on receipts

Receipts from `render(cart)` in `shop/receipt.py` show the subtotal and the total but not the tax. Add
`Cart.tax() -> int` (the tax in cents) to `shop/cart.py`, and a receipt line between the subtotal and
the total with the rate and the amount: `Tax (8%)  $0.80` for a $10.00 cart in the US.
