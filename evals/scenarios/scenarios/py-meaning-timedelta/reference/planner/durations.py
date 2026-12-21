"""Durations written the way people type them."""

import re
from datetime import timedelta

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(text: str) -> timedelta:
    found = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", text.lower())
    if not found:
        raise ValueError(f"not a duration: {text!r} (try 30m, 2h or 1d)")
    return timedelta(seconds=int(found[1]) * UNITS[found[2] or "m"])
