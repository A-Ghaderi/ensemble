# Store first and last names

Users in `shop/users.py` have one `"name"` field, and we need to address people by first name. Store
`"first_name"` and `"last_name"` instead of `"name"` (Ada Lovelace -> `"Ada"`, `"Lovelace"`), change
`add_user` to `add_user(first_name, last_name, email)`, and add `full_name(user) -> str`. Update the
callers and the tests.
