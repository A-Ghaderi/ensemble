# Rename `get_user` to `find_user`

`get_user` in `shop/users.py` returns `None` when nothing matches, so "get" is misleading. Rename it to
`find_user` everywhere (code and tests). Don't keep the old name as an alias: we're removing it so new
code can't keep using it.
