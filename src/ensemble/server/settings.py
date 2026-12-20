"""Per-project settings: coordination policy and the timing knobs of leases, presence and alerts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Final, cast

from typing_extensions import TypedDict

from ..domain import POLICIES, Policy
from .errors import InvalidInput


class SettingsDict(TypedDict):
    policy: Policy
    recent_edit_minutes: float
    auto_claim_minutes: float
    intent_claim_hours: float
    session_idle_minutes: float
    session_expire_minutes: float
    notification_dedupe_minutes: float
    retention_days: float
    github_repo: str
    github_allow: str
    auto_quiet: bool


# Inclusive bounds for numeric settings.
LIMITS: Final[dict[str, tuple[float, float]]] = {
    "recent_edit_minutes": (1, 24 * 60),
    "auto_claim_minutes": (1, 24 * 60),
    "intent_claim_hours": (1, 7 * 24),
    "session_idle_minutes": (1, 24 * 60),
    "session_expire_minutes": (5, 7 * 24 * 60),
    "notification_dedupe_minutes": (0, 24 * 60),
    "retention_days": (1, 3650),
}


@dataclass(frozen=True)
class ProjectSettings:
    policy: Policy = "guarded"
    recent_edit_minutes: float = 30
    """How long an edit keeps counting as someone's "recent" work on a file."""
    auto_claim_minutes: float = 20
    """Lease on a file taken (and renewed) implicitly by editing it."""
    intent_claim_hours: float = 8
    """Lease on claims taken through a declared intent."""
    session_idle_minutes: float = 10
    session_expire_minutes: float = 240
    """After this much silence a session ends and its leases are released."""
    notification_dedupe_minutes: float = 15
    retention_days: float = 90
    """Activity older than this is deleted: edits, notifications, events, warnings and their ratings,
    finished intents and claims, ended sessions (and their focus). Decisions stay."""
    github_repo: str = ""
    """``owner/name`` of the GitHub repository whose pull requests the Ensemble GitHub App checks
    (empty: not linked)."""
    github_allow: str = ""
    """Who may join with ``ensemble login`` (GitHub): ``collaborators`` (push access to ``github_repo``)
    and/or GitHub logins, comma-separated. Empty: join codes only."""
    auto_quiet: bool = True
    """Stop low and medium warnings of a kind the team keeps rating not useful (see ``noise.py``)."""

    @classmethod
    def from_stored(cls, raw: Mapping[str, Any] | None) -> ProjectSettings:
        """Defaults overlaid with stored values; unknown or malformed keys are ignored."""
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in (raw or {}).items() if k in known}
        if values.get("policy") not in POLICIES:
            values.pop("policy", None)
        for key in LIMITS:
            if key in values and not _is_number(values[key]):
                values.pop(key)
        if not isinstance(values.get("github_repo", ""), str) or not _valid_repo(values.get("github_repo", "")):
            values.pop("github_repo", None)
        if not isinstance(values.get("github_allow", ""), str) or _clean_allow(values.get("github_allow", "")) is None:
            values.pop("github_allow", None)
        if not isinstance(values.get("auto_quiet", True), bool):
            values.pop("auto_quiet")
        return cls(**values)

    def with_changes(self, changes: Mapping[str, object]) -> ProjectSettings:
        """A validated copy with *changes* applied (``None`` values are ignored)."""
        updates: dict[str, Any] = {}
        for key, value in changes.items():
            if value is None:
                continue
            if key == "policy":
                if value not in POLICIES:
                    raise InvalidInput(f"policy must be one of {', '.join(POLICIES)}")
            elif key == "github_repo":
                repos = github_repos(value) if isinstance(value, str) else None
                if repos is None:
                    raise InvalidInput(
                        "github_repo must look like owner/name, or for a project of several repositories "
                        "owner/name:prefix entries, comma-separated (empty to unlink)"
                    )
                updates[key] = ", ".join(r + (f":{prefix}" if prefix else "") for r, prefix in repos.values())
                continue
            elif key == "github_allow":
                allow = _clean_allow(value) if isinstance(value, str) else None
                if allow is None:
                    raise InvalidInput(
                        "github_allow must be 'collaborators' and/or GitHub logins, comma-separated (or empty)"
                    )
                updates[key] = allow
                continue
            elif key == "auto_quiet":
                if not isinstance(value, bool):
                    raise InvalidInput("auto_quiet must be true or false")
            elif key in LIMITS:
                low, high = LIMITS[key]
                if not _is_number(value) or not low <= cast(float, value) <= high:
                    raise InvalidInput(f"{key} must be a number between {low:g} and {high:g}")
            else:
                raise InvalidInput(f"unknown setting '{key}'")
            updates[key] = value
        return replace(self, **updates)

    def to_dict(self) -> SettingsDict:
        return cast(SettingsDict, asdict(self))

    # Durations in seconds, for arithmetic against the clock.
    @property
    def recent_edit_window(self) -> float:
        return self.recent_edit_minutes * 60

    @property
    def auto_claim_ttl(self) -> float:
        return self.auto_claim_minutes * 60

    @property
    def intent_claim_ttl(self) -> float:
        return self.intent_claim_hours * 3600

    @property
    def idle_after(self) -> float:
        return self.session_idle_minutes * 60

    @property
    def expire_after(self) -> float:
        return self.session_expire_minutes * 60

    @property
    def dedupe_window(self) -> float:
        return self.notification_dedupe_minutes * 60

    @property
    def repos(self) -> dict[str, tuple[str, str]]:
        """Linked GitHub repositories: lower-cased ``owner/name`` → (``owner/name``, path prefix)."""
        return github_repos(self.github_repo) or {}


GITHUB_REPO = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


_PREFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")


def github_repos(value: str) -> dict[str, tuple[str, str]] | None:
    """``owner/name`` or ``owner/name:prefix`` entries, comma-separated, as lower-cased name →
    (name, prefix); ``None`` if malformed. The prefix is the repository's name in a multi-repo
    project (``ensemble repo``): its paths are ``prefix/…`` there."""
    repos: dict[str, tuple[str, str]] = {}
    for entry in (e.strip() for e in value.split(",")):
        if not entry:
            continue
        name, _, prefix = entry.partition(":")
        if not GITHUB_REPO.match(name) or (prefix and not _PREFIX.match(prefix)) or name.lower() in repos:
            return None
        repos[name.lower()] = (name, prefix)
    return repos


def _valid_repo(value: str) -> bool:
    return github_repos(value) is not None


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


GITHUB_LOGIN: Final = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
COLLABORATORS: Final = "collaborators"


def _clean_allow(raw: str) -> str | None:
    """``github_allow`` normalised (``None``: invalid)."""
    items = [i.strip() for i in raw.split(",") if i.strip()]
    if any(i != COLLABORATORS and not GITHUB_LOGIN.match(i) for i in items):
        return None
    return ",".join(dict.fromkeys(items))


def allowed_logins(allow: str) -> tuple[set[str], bool]:
    """Lower-cased logins on the list, and whether repository collaborators may join too."""
    items = {i.lower() for i in allow.split(",") if i}
    return items - {COLLABORATORS}, COLLABORATORS in items
