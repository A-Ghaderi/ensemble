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


    def __str__(self) -> str:
        box = "[x]" if self.done else "[ ]"
        due = f" (due {self.due:%Y-%m-%d %H:%M})" if self.due else ""
        return f"{box} {self.title}{due}"
