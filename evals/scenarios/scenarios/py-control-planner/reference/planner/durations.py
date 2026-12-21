"""Durations written the way people type them."""

import re

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
ORDER = "dhms"


def parse_duration(text: str) -> int:
    text = text.strip().lower()
    if re.fullmatch(r"\d+", text):
        return int(text) * 60
    parts = re.findall(r"(\d+)([smhd])", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        raise ValueError(f"not a duration: {text!r} (try 30m, 2h or 1d)")
    ranks = [ORDER.index(u) for _, u in parts]
    if ranks != sorted(set(ranks)):
        raise ValueError(f"not a duration: {text!r} (largest unit first, each once)")
    return sum(int(n) * UNITS[u] for n, u in parts)
