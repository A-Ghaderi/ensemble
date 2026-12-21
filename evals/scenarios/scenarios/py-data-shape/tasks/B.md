# Receipts should show the customer

Receipts from `render(cart)` in `shop/receipt.py` don't say who bought. Make the first line
`Customer: <full name>`, using the user of `cart.user_id` from `shop/users.py` (for user 1:
`Customer: Ada Lovelace`), or `Customer: unknown` if there is no such user.
