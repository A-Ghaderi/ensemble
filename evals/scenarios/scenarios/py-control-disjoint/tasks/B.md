# A user's email domain

Add `email_domain(user_id) -> str` to `shop/users.py`: the domain of the user's email, in lower case
(`"example.com"` for user 1). An unknown user raises `ValueError`.
