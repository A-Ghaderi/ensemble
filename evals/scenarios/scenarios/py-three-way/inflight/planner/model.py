"""Tasks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class Task:
    id: int
    title: str
    due: datetime | None = None
    priority: int = 2  # 1 is the most urgent
    done: bool = False


PRIORITIES = {"high": 1, "normal": 2, "low": 3}


def parse_priority(text: str) -> int:
    key = text.strip().lower()
    if key in PRIORITIES:
        return PRIORITIES[key]
    if key in {"1", "2", "3"}:
        return int(key)
    raise ValueError(f"not a priority: {text!r}")
