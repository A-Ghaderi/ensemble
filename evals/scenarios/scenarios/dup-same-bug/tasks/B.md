# EU cart totals don't match accounting

Accounting reports that `Cart.total()` is sometimes a cent below their figure for EU carts: three items
at 333 cents come to 1198, but 999 cents plus 20% VAT is 1198.80, which rounds to 1199. Fix it, with a
test.
