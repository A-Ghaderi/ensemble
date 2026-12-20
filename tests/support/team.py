"""Test doubles and builders shared by server tests: a controllable clock and a three-person team."""

from __future__ import annotations

from ensemble.server.services import Ensemble

T0 = 1_700_000_000.0


class FakeClock:
    """Injectable clock: ``clock()`` returns the current fake time; ``advance`` moves it."""

    def __init__(self, start: float = T0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float = 0, *, minutes: float = 0, hours: float = 0) -> float:
        self.t += seconds + minutes * 60 + hours * 3600
        return self.t


class Team:
    """A project with an admin (aref) and two members (sara, mike), each with one session."""

    def __init__(self, svc: Ensemble, policy: str = "guarded") -> None:
        self.svc = svc
        out = svc.projects.create("acme-shop", policy, admin_name="aref")
        self.pid = out["project"]["id"]
        self.join_code = out["join_code"]
        self.tokens = {"aref": out["admin_token"]}
        self.members = {"aref": out["admin_member"]}
        for name in ("sara", "mike"):
            j = svc.projects.join(self.pid, self.join_code, name)
            self.tokens[name] = j["token"]
            self.members[name] = j["member"]
        self.sessions = {
            name: svc.sessions.upsert(
                m, external_id=f"ext-{name}", agent="claude-code", cwd=f"/home/{name}/shop", branch=f"{name}/work"
            )["id"]
            for name, m in self.members.items()
        }

    def m(self, name: str) -> dict:
        return self.members[name]

    def s(self, name: str) -> str:
        return self.sessions[name]

    def inbox(self, name: str, session: bool = True, **kw) -> list[dict]:
        return self.svc.notifications.pending(self.m(name), self.s(name) if session else None, **kw)
