"""Claims: time-boxed leases on files (optionally one symbol) that tell others "I'm working here"."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from ...domain import ClaimMode, ClaimSource
from ...humanize import truncate
from ...paths import literal_prefix, matches, normalize_path, normalize_pattern, patterns_overlap, symbols_overlap
from ...untrusted import quote, suspicious
from ..conflicts import owned_by
from ..errors import Conflict, InvalidInput, NotFound, PermissionDenied
from ..records import ClaimConflict, ClaimRecord, ClaimResult, HandoffResult, MemberRecord, ReleaseResult
from ..tokens import new_id
from .context import MAX_PATTERNS, ServiceContext, claim_summary, clean_patterns
from .notifications import NotificationService

DEFAULT_TTL_MINUTES: Final = 120.0
MAX_TTL_MINUTES: Final = 7 * 24 * 60.0
# Exclusive claims block teammates, so they are kept narrow and short: one can't lock the whole repo
# (by accident or on purpose), and a forgotten manual one lapses within a day.
MAX_EXCLUSIVE_TTL_MINUTES: Final = 24 * 60.0
MAX_EXCLUSIVE_PER_MEMBER: Final = 100
REASON_LIMIT: Final = 300


class ClaimService:
    def __init__(self, ctx: ServiceContext, notifications: NotificationService) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.notifications = notifications

    def active(self, project_id: str) -> list[ClaimRecord]:
        return self.ctx.active_claims(project_id)

    def create(
        self,
        actor: MemberRecord,
        *,
        patterns: Sequence[str],
        mode: ClaimMode = "soft",
        symbol: str | None = None,
        reason: str | None = None,
        session_id: str | None = None,
        intent_id: str | None = None,
        ttl_minutes: float | None = None,
    ) -> ClaimResult:
        """Claim *patterns*. An exclusive claim is refused (``Conflict``) while someone else holds an
        exclusive claim on an overlapping pattern, unless the project policy is advisory."""
        project_id = actor["project_id"]
        self.ctx.own_session(actor, session_id)
        self.ctx.flag_injection(project_id, actor["name"], "claim reason", reason)
        if mode not in ("exclusive", "soft"):
            raise InvalidInput("mode must be exclusive or soft")
        wanted = sorted({normalize_pattern(p) for p in patterns if p and p.strip()})
        if not wanted:
            raise InvalidInput("at least one pattern required")
        if len(wanted) > MAX_PATTERNS:
            raise InvalidInput(f"at most {MAX_PATTERNS} patterns per claim")
        if mode == "exclusive":
            self._check_exclusive(actor, wanted)
        if intent_id:
            intent = self.store.intents.get(project_id, intent_id)
            if intent is None:
                raise NotFound("intent not found")
            if intent["member_id"] != actor["id"]:
                raise PermissionDenied("intent belongs to another member")
        settings = self.ctx.settings(project_id)
        ttl = ttl_minutes or (settings.intent_claim_ttl / 60 if intent_id else DEFAULT_TTL_MINUTES)
        ttl = max(1.0, min(float(ttl), MAX_TTL_MINUTES))
        if mode == "exclusive" and not intent_id:
            ttl = min(ttl, MAX_EXCLUSIVE_TTL_MINUTES)

        # Read and insert under one transaction so two racing exclusive claims can't both win.
        with self.store.transaction():
            conflicts = self._conflicts(actor, wanted, mode, symbol, session_id)
            refused = [c for c in conflicts if c["severity"] == "block"]
            if mode == "exclusive" and refused and settings.policy != "advisory":
                raise Conflict("cannot take exclusive claim: " + "; ".join(c["message"] for c in refused[:5]))
            now = self.ctx.now()
            source: ClaimSource = "intent" if intent_id else "manual"
            created: list[str] = []
            for pattern in wanted:
                claim_id = new_id("clm")
                self.store.claims.insert(
                    id=claim_id,
                    project_id=project_id,
                    member_id=actor["id"],
                    session_id=session_id,
                    intent_id=intent_id,
                    pattern=pattern,
                    symbol=symbol,
                    mode=mode,
                    source=source,
                    reason=truncate(reason, REASON_LIMIT) or None,
                    created_at=now,
                    expires_at=now + ttl * 60,
                )
                created.append(claim_id)
            claims = [c for c in (self.store.claims.get(i) for i in created) if c is not None]
            self.ctx.emit(
                project_id,
                "claim.created",
                actor["name"],
                {"claims": [claim_summary(c) for c in claims], "intent_id": intent_id},
            )
            if not intent_id:  # intents notify about their overlaps themselves
                self._tell_holders(actor, conflicts, mode, reason, created[0])
        return {"claims": claims, "conflicts": conflicts}

    def _check_exclusive(self, actor: MemberRecord, patterns: list[str]) -> None:
        too_broad = [p for p in patterns if not literal_prefix(p)]
        if too_broad:
            raise InvalidInput(
                f"an exclusive claim must name a directory or file, not {', '.join(too_broad[:3])}: "
                "claim a narrower path (e.g. src/billing/**), or make it a soft claim"
            )
        held = sum(
            1
            for c in self.ctx.active_claims(actor["project_id"])
            if c["member_id"] == actor["id"] and c["mode"] == "exclusive"
        )
        if held + len(patterns) > MAX_EXCLUSIVE_PER_MEMBER:
            raise InvalidInput(
                f"you already hold {held} exclusive claims (limit {MAX_EXCLUSIVE_PER_MEMBER}); release some first"
            )

    def _conflicts(
        self, actor: MemberRecord, patterns: list[str], mode: ClaimMode, symbol: str | None, session_id: str | None
    ) -> list[ClaimConflict]:
        found: list[ClaimConflict] = []
        held = self.ctx.active_claims(actor["project_id"])
        for pattern in patterns:
            for claim in held:
                mine = owned_by(claim, session_id, actor["id"]) or (
                    claim["member_id"] == actor["id"] and not session_id
                )
                if mine or not patterns_overlap(pattern, claim["pattern"]):
                    continue
                if symbol and claim["symbol"] and not symbols_overlap(symbol, claim["symbol"]):
                    continue
                if claim["mode"] != "exclusive" and mode != "exclusive":
                    continue  # soft over soft: allowed silently
                exclusive = claim["mode"] == "exclusive"
                why = f" — {claim['reason']}" if claim["reason"] else ""
                found.append(
                    {
                        "pattern": pattern,
                        "claim_id": claim["id"],
                        "member": claim["member_name"],
                        "mode": claim["mode"],
                        "held_pattern": claim["pattern"],
                        "reason": claim["reason"],
                        "severity": "block" if exclusive else "medium",
                        "message": f"{claim['member_name']} holds {'an' if exclusive else 'a'} {claim['mode']} claim "
                        f"on `{claim['pattern']}`{why}",
                    }
                )
        return found

    def _tell_holders(
        self, actor: MemberRecord, conflicts: list[ClaimConflict], mode: ClaimMode, reason: str | None, new_claim: str
    ) -> None:
        for conflict in conflicts:
            holder = self.store.claims.get(conflict["claim_id"])
            if holder is None or holder["member_id"] == actor["id"]:
                continue
            self.notifications.notify(
                actor["project_id"],
                member_id=holder["member_id"],
                session_id=holder["session_id"],
                kind="claim_overlap",
                severity="medium",
                title=f"{actor['name']} claimed `{conflict['pattern']}` ({mode}), overlapping your claim on "
                f"`{conflict['held_pattern']}`",
                body=quote(reason),
                ref={"claim_id": new_claim, "by": actor["name"]},
                dedupe=f"claimov:{conflict['claim_id']}:{actor['id']}",
            )

    def release(
        self,
        actor: MemberRecord,
        *,
        claim_ids: Sequence[str] | None = None,
        patterns: Sequence[str] | None = None,
        session_id: str | None = None,
    ) -> ReleaseResult:
        """Release by id (own claims, or anyone's for admins), by pattern (own), or a whole session's."""
        project_id = actor["project_id"]
        active = self.ctx.active_claims(project_id)
        targets: list[ClaimRecord] = []
        if claim_ids:
            for claim in active:
                if claim["id"] not in claim_ids:
                    continue
                if claim["member_id"] != actor["id"] and actor["role"] != "admin":
                    raise PermissionDenied(f"claim {claim['id']} belongs to {claim['member_name']}")
                targets.append(claim)
        if patterns:
            wanted = set(clean_patterns(patterns, limit=len(patterns)))
            targets += [
                c
                for c in active
                if c["member_id"] == actor["id"]
                and c["pattern"] in wanted
                and (not session_id or c["session_id"] == session_id)
                and c not in targets
            ]
        if not claim_ids and not patterns and session_id:
            self.ctx.own_session(actor, session_id)
            targets = [c for c in active if c["session_id"] == session_id]
        if not targets:
            return {"released": 0}

        self.store.claims.release([c["id"] for c in targets], self.ctx.now())
        self.ctx.emit(project_id, "claim.released", actor["name"], {"claims": [claim_summary(c) for c in targets]})
        for claim in targets:
            if claim["member_id"] != actor["id"]:
                self.notifications.notify(
                    project_id,
                    member_id=claim["member_id"],
                    session_id=claim["session_id"],
                    kind="claim_released",
                    severity="medium",
                    title=f"{actor['name']} (admin) released your claim on `{claim['pattern']}`",
                    ref={"claim_id": claim["id"]},
                )
        return {"released": len(targets)}

    def request_handoff(
        self, actor: MemberRecord, path: str, message: str = "", session_id: str | None = None
    ) -> HandoffResult:
        """Ask everyone else holding a claim on *path* to release it."""
        project_id = actor["project_id"]
        self.ctx.flag_injection(project_id, actor["name"], "handoff request", message)
        path = normalize_path(path)
        holders = [
            c
            for c in self.ctx.active_claims(project_id)
            if matches(c["pattern"], path) and c["member_id"] != actor["id"]
        ]
        if not holders:
            raise NotFound(f"nobody else holds a claim on `{path}`")
        asked: set[str] = set()
        for claim in holders:
            if claim["member_id"] in asked:
                continue
            asked.add(claim["member_id"])
            self.notifications.notify(
                project_id,
                member_id=claim["member_id"],
                session_id=claim["session_id"],
                kind="handoff_request",
                # teammate text never escalates itself: a flagged request can't interrupt anyone
                severity="info" if suspicious(message) else "high",
                title=f"{actor['name']} needs `{path}` (your {claim['mode']} claim on `{claim['pattern']}`)",
                body=quote(message, 1000) or "Please release the claim when you can, or reply with send_message.",
                ref={"path": path, "claim_id": claim["id"], "by": actor["name"]},
            )
        names = sorted({c["member_name"] for c in holders})
        self.ctx.emit(project_id, "handoff.requested", actor["name"], {"path": path, "holders": names})
        return {"notified": names}
