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
    every: str | None = None
    """How often the task repeats (a duration such as ``"7d"``), or ``None``."""
