# `get_user` should raise for unknown ids

`get_user` in `shop/users.py` returns `None` for an unknown id, and callers forget to check, then fail
later with a confusing `TypeError`. Make it raise instead: add `class UserNotFound(KeyError)` to
`shop/users.py` and raise it from `get_user` when the id is unknown (its return type becomes a plain
dict). Update everything that relies on the old behaviour, and the tests.
