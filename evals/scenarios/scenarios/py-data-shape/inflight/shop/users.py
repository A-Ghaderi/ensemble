"""Customers, kept in memory."""

from __future__ import annotations

USERS: dict[int, dict[str, object]] = {
    1: {"id": 1, "first_name": "Ada", "last_name": "Lovelace", "email": "ada@example.com"},
    2: {"id": 2, "first_name": "Alan", "last_name": "Turing", "email": "alan@example.org"},
}


def get_user(user_id: int) -> dict[str, object] | None:
    return USERS.get(user_id)


def full_name(user: dict[str, object]) -> str:
    return f"{user['first_name']} {user['last_name']}"


def add_user(first_name: str, last_name: str, email: str) -> dict[str, object]:
    user_id = max(USERS, default=0) + 1
    USERS[user_id] = {"id": user_id, "first_name": first_name, "last_name": last_name, "email": email}
    return USERS[user_id]
