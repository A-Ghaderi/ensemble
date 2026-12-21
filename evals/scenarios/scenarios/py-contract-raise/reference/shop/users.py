"""Customers, kept in memory."""

from __future__ import annotations

USERS: dict[int, dict[str, object]] = {
    1: {"id": 1, "name": "Ada Lovelace", "email": "ada@example.com"},
    2: {"id": 2, "name": "Alan Turing", "email": "alan@example.org"},
}


class UserNotFound(KeyError):
    pass


def get_user(user_id: int) -> dict[str, object]:
    if user_id not in USERS:
        raise UserNotFound(user_id)
    return USERS[user_id]


def add_user(name: str, email: str) -> dict[str, object]:
    user_id = max(USERS, default=0) + 1
    USERS[user_id] = {"id": user_id, "name": name, "email": email}
    return USERS[user_id]
