# Receipts should show the customer

Receipts from `render(cart)` in `shop/receipt.py` don't say who bought. Make the first line
`Customer: <name>`, using the user of `cart.user_id` from `shop/users.py` (for user 1:
`Customer: Ada Lovelace`). If there is no such user, the line is `Customer: unknown`; a receipt must
never fail because of that.
