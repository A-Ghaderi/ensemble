"""Team coordination without a server: teammates share their work through the git remote they already use.

Each person runs the server ``ensemble up`` starts on their own machine. A sync round (the daemon runs one
every few seconds; ``ensemble sync`` runs one by hand):

1. **publishes** this member's work (live sessions, open intents, claims, unmerged changes, recent edits
   and messages) as one JSON file in a commit of its own, force-pushed to
   ``refs/ensemble/v1/members/<name>`` on the remote. That is not a branch: nothing shows up in pull
   requests or ``git log``, and each person writes only their own ref, so pushes never conflict. Where
   the remote refuses refs outside ``refs/heads`` (Claude Code cloud sessions push through a proxy that
   does), the snapshot goes to the branch ``ensemble/sync/<name>`` instead, with ``[skip ci]`` in its
   message so it starts no CI;
2. **fetches** everyone's refs and sync branches into ``refs/ensemble-sync/…`` (the newer of the two
   when a member has both) and **mirrors** each teammate into the
   local server, as a member of the local project acting through the same API a teammate on a shared
   server would use. Overlaps, merge-conflict predictions and notifications then come from the local
   server exactly as they would from a team server, on both sides.

Everyone who can push to the repository can write these refs, so each snapshot is signed with a key of
the machine that made it (:mod:`ensemble.daemon.signing`); teammates pin that key the first time they see
a name and refuse snapshots on that name's ref that it did not sign. What is shared is what a team server
would see (file paths, line ranges, intents, messages), never code; a checkout's folder and host name are
left out. Expect teammates' work to arrive within about half a minute while both daemons run
(``SYNC_ACTIVE`` each way plus a push).

Standard library only (and ``ssh-keygen`` for signatures): the daemon loads it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import subprocess
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from .. import __version__
from ..client import ApiError, Client, Config
from ..locks import try_lock
from ..paths import REPO_CONFIG_DIR
from . import signing

log = logging.getLogger("ensemble.sync")

FORMAT: Final = 1
"""Snapshot format. A newer one is skipped with a request to update (``ensemble update``)."""
TEAM_FILE: Final = "team.json"
"""``.ensemble/team.json``, committed: ``{"sync": "git", "remote": "origin"}`` turns git sync on."""
REF_PREFIX: Final = "refs/ensemble/v1/members/"
FETCHED_PREFIX: Final = "refs/ensemble-sync/v1/members/"
BRANCH_PREFIX: Final = "refs/heads/ensemble/sync/"
"""Where a member's snapshot goes when the remote refuses :data:`REF_PREFIX` (a cloud session's proxy)."""
FETCHED_BRANCH_PREFIX: Final = "refs/ensemble-sync/v1/branches/"


def in_cloud_session() -> bool:
    """A Claude Code cloud session: git goes through a proxy that pushes branches only, with credentials."""
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def cloud_member(base: str) -> str:
    """The name a cloud session syncs as: ``<base>-cloud-<4 hex>``, kept for the life of its VM.

    Each cloud session runs on a fresh VM with a fresh signing key, so under the person's own name its
    snapshots would look like someone posing as them, and two of their sessions would overwrite each
    other's. A name of its own is trusted the first time teammates see it, like any new teammate."""
    suffix = f"-cloud-{machine_id()[:4]}"
    if base.endswith(suffix):
        return base
    return base[: 39 - len(suffix)].rstrip("-._") + suffix


SNAPSHOT: Final = "snapshot.json"
SIGNATURE: Final = "snapshot.sig"
KEYS_DIR: Final = f"{REPO_CONFIG_DIR}/keys"
"""``.ensemble/keys/<name>.pub``, committed: the keys whose snapshots count as *name*'s (reviewed like code)."""
MAX_SNAPSHOT_BYTES: Final = 2_000_000
EDIT_WINDOW: Final = 30 * 60.0
"""Edits shared for this long (and imported only if this recent): what counts as someone's recent work."""
MESSAGE_WINDOW: Final = 24 * 3600.0
KEEPALIVE: Final = 240.0
"""Publish at least this often while running, so teammates' copies of your sessions don't go idle (10 min)."""
STALE: Final = 15 * 60.0
"""A snapshot this old means its machine stopped syncing: its sessions end (its intents and claims stay)."""
SYNC_ACTIVE: Final = 10.0
SYNC_IDLE: Final = 60.0
GIT_TIMEOUT: Final = 60.0
SESSION_TIMEOUT: Final = 8.0
"""Longest a session's start waits on git (each git command; the round itself waits half of it)."""
MEMBER_NAME: Final = re.compile(r"^[a-z0-9][a-z0-9._-]{0,38}$")
WORKSPACE_KEY: Final = re.compile(r"[^A-Za-z0-9._:-]")
INTENT_FIELDS: Final = ("title", "description", "scope", "symbols", "status")
OPEN: Final = ("active", "blocked", "paused")
SHARED_CLAIM_SOURCES: Final = ("manual", "intent")
"""Edit leases (``auto``) are not shared: the edits that took them are, and take them again."""


# --------------------------------------------------------------------------- configuration and local files


def team_settings(root: str) -> dict[str, Any] | None:
    """``.ensemble/team.json`` when it turns git sync on, else ``None``."""
    try:
        with open(os.path.join(root, REPO_CONFIG_DIR, TEAM_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("sync") != "git":
        return None
    remote = data.get("remote")
    return {
        "sync": "git",
        "remote": remote if isinstance(remote, str) and remote else "origin",
        "public": data.get("public") is True,
    }


def write_team_settings(root: str, remote: str = "origin", *, public: bool = False) -> str:
    path = os.path.join(root, REPO_CONFIG_DIR, TEAM_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    settings: dict[str, Any] = {"sync": "git", "remote": remote}
    if public:
        settings["public"] = True  # the team chose to sync through a remote anyone can read
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    return path


_SCP_LIKE = re.compile(r"^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+)$")


def anonymous_url(url: str) -> str | None:
    """The ``https://`` form of a remote URL, to ask whether it can be read without credentials.

    ``git@github.com:acme/shop.git`` and ``ssh://git@host/acme/shop`` become ``https://host/acme/shop``;
    credentials in a URL are dropped; local paths and ``file://`` give ``None`` (nothing public there).
    """
    url = url.strip()
    if url.startswith(("https://", "http://")):
        scheme, _, rest = url.partition("://")
        return f"{scheme}://{rest.split('@', 1)[-1]}"
    if url.startswith("ssh://"):
        rest = url.removeprefix("ssh://").split("@", 1)[-1]
        host, _, path = rest.partition("/")
        return f"https://{host.split(':')[0]}/{path}" if path else None
    match = _SCP_LIKE.match(url)
    if match and "/" not in match.group(1) and not os.path.exists(url):
        return f"https://{match.group(1)}/{match.group(2).lstrip('/')}"
    return None


def publicly_readable(root: str, remote: str, timeout: float = 15.0) -> bool:
    """Whether anyone can read *remote* without credentials (then so could they read what git sync shares)."""
    try:
        url = subprocess.run(
            ["git", "remote", "get-url", remote],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    anonymous = anonymous_url(url)
    if anonymous is None:
        return False
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": "", "GCM_INTERACTIVE": "never"}
    command = ["git", "-c", "credential.helper=", "-c", "core.askPass=", "ls-remote", "--heads", anonymous]
    try:
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def data_home() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "ensemble")


def _read_json(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_private(path: str, data: Mapping[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def machine_id() -> str:
    """A random id for this machine (kept), so two people who picked the same name are told apart."""
    path = os.path.join(data_home(), "machine_id")
    try:
        with open(path, encoding="utf-8") as f:
            known = f.read().strip()
        if known:
            return known
    except OSError:
        pass
    new = secrets.token_hex(8)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(new + "\n")
    return new


def state_path(project_id: str) -> str:
    return os.path.join(data_home(), "sync", f"{project_id}.json")


def load_state(project_id: str) -> dict[str, Any]:
    return _read_json(state_path(project_id))


def join_code(server: str, project_id: str) -> str:
    """The local project's join code, as ``ensemble up`` keeps it; a new one (kept) if it isn't known."""
    projects_file = os.path.join(data_home(), "projects.json")
    projects = _read_json(projects_file)
    known = projects.get(project_id) or {}
    code = known.get("join_code")
    if isinstance(code, str) and code:
        return code
    try:
        with open(os.path.join(data_home(), "admin_token"), encoding="utf-8") as f:
            admin = f.read().strip()
    except OSError:
        raise SyncError("this project isn't on the server `ensemble up` runs here; git sync needs that") from None
    fresh = Client(server).request("POST", f"/api/v1/admin/projects/{project_id}/join-code", {}, token=admin)
    code = str(fresh["join_code"])
    projects[project_id] = {"server": server.rstrip("/"), "join_code": code}
    _write_private(projects_file, projects)
    return code


class SyncError(Exception):
    """A round could not run (git refused, the remote is unreachable, …); the message says why."""


class Untrusted(SyncError):
    """A snapshot on a teammate's ref that their machine did not sign: it is not mirrored."""


# --------------------------------------------------------------------------- git


STALL_SECONDS: Final = 30
"""A fetch or push that moves (almost) nothing for this long has stalled: git gives up on it."""


def network_env(root: str, *, batch: bool) -> dict[str, str]:
    """The environment for git commands that reach the remote: they never prompt for a password and give
    up on a remote that stopped answering, instead of hanging until a timeout kills them.

    *batch*: ssh may not ask anything either (no passphrase): for background syncs. A user's own ssh
    setup (``GIT_SSH_COMMAND``, ``GIT_SSH`` or ``core.sshCommand``: a key or a wrapper) is left alone.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    env.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "1000")  # bytes per second, over...
    env.setdefault("GIT_HTTP_LOW_SPEED_TIME", str(STALL_SECONDS))
    if not (env.get("GIT_SSH_COMMAND") or env.get("GIT_SSH") or _ssh_command_configured(root)):
        options = f"-o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax={STALL_SECONDS // 10}"
        env["GIT_SSH_COMMAND"] = f"ssh {'-o BatchMode=yes ' if batch else ''}{options}"
    return env


def _ssh_command_configured(root: str) -> bool:
    try:
        found = subprocess.run(
            ["git", "config", "--get", "core.sshCommand"], cwd=root, capture_output=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(found.stdout.strip())


class Transport:
    """The remote, through the ``git`` command (the user's own credentials, never a prompt)."""

    def __init__(self, root: str, remote: str = "origin", timeout: float = GIT_TIMEOUT) -> None:
        self.root = root
        self.remote = remote
        self.timeout = timeout
        env = network_env(root, batch=True)
        # snapshot commits are Ensemble's, not the user's: no name or email of theirs goes into them
        env.update(
            GIT_AUTHOR_NAME="Ensemble",
            GIT_AUTHOR_EMAIL="ensemble@localhost",
            GIT_COMMITTER_NAME="Ensemble",
            GIT_COMMITTER_EMAIL="ensemble@localhost",
        )
        self.env = env
        self.via_branch = in_cloud_session()
        """Publish to :data:`BRANCH_PREFIX`: set in a cloud session, or once the remote refused a ref."""

    def git(self, *args: str, data: bytes | None = None) -> bytes:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=self.root,
                env=self.env,
                input=data,
                capture_output=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SyncError(f"git {args[0]} failed: {error}") from None
        if result.returncode != 0:
            message = result.stderr.decode(errors="replace").strip().splitlines()
            raise SyncError(f"git {args[0]}: {message[-1] if message else f'exit {result.returncode}'}")
        return result.stdout

    def has_remote(self) -> bool:
        try:
            self.git("remote", "get-url", self.remote)
        except SyncError:
            return False
        return True

    def publish(self, member: str, payload: bytes, signature: bytes | None = None) -> str:
        """Write *payload* (and its *signature*) as this member's snapshot and push it; returns the commit."""
        blob = self.git("hash-object", "-w", "--stdin", data=payload).decode().strip()
        entries = f"100644 blob {blob}\t{SNAPSHOT}\n"
        if signature:
            sig = self.git("hash-object", "-w", "--stdin", data=signature).decode().strip()
            entries += f"100644 blob {sig}\t{SIGNATURE}\n"
        tree = self.git("mktree", data=entries.encode()).decode().strip()
        if not self.via_branch:
            commit = self._commit(tree, f"Ensemble: {member}'s work")
            try:
                self.git("push", "--quiet", "--no-verify", self.remote, f"+{commit}:{REF_PREFIX}{member}")
                return commit
            except SyncError as refused:
                log.info("pushing %s%s failed (%s): trying the sync branch", REF_PREFIX, member, refused)
        # a branch: CI on push would otherwise run for every snapshot
        commit = self._commit(tree, f"Ensemble: {member}'s work [skip ci]")
        self.git("push", "--quiet", "--no-verify", self.remote, f"+{commit}:{BRANCH_PREFIX}{member}")
        self.via_branch = True
        return commit

    def where(self, member: str) -> str:
        """Where this transport publishes *member*'s snapshot (for messages)."""
        return f"{BRANCH_PREFIX if self.via_branch else REF_PREFIX}{member}".removeprefix("refs/heads/")

    def prune(self, older_than: float, now: float) -> list[str]:
        """Delete the remote's sync branches whose snapshot is more than *older_than* seconds old (each cloud
        session leaves one, and its proxy can't delete it); returns the names."""
        self.fetch()
        listing = self.git("for-each-ref", "--format=%(refname) %(committerdate:unix)", FETCHED_BRANCH_PREFIX).decode()
        gone: list[str] = []
        for line in listing.splitlines():
            ref, _, date = line.partition(" ")
            name = ref.removeprefix(FETCHED_BRANCH_PREFIX)
            if MEMBER_NAME.match(name) and date.isdigit() and now - int(date) > older_than:
                self.git("push", "--quiet", "--no-verify", self.remote, f":{BRANCH_PREFIX}{name}")
                self.git("update-ref", "-d", ref)
                gone.append(name)
        return gone

    def _commit(self, tree: str, message: str) -> str:
        return self.git("commit-tree", "--no-gpg-sign", tree, "-m", message).decode().strip()

    def fetch(self) -> dict[str, str]:
        """Everyone's latest snapshot commit, by member name."""
        self.git(
            *("-c", "gc.auto=0", "-c", "maintenance.auto=false"),  # every few seconds: no housekeeping each time
            *("fetch", "--quiet", "--no-tags", "--prune", self.remote),
            f"+{REF_PREFIX}*:{FETCHED_PREFIX}*",
            f"+{BRANCH_PREFIX}*:{FETCHED_BRANCH_PREFIX}*",
        )
        found: dict[str, str] = {}
        when: dict[str, int] = {}
        for prefix in (FETCHED_PREFIX, FETCHED_BRANCH_PREFIX):
            listing = self.git(
                "for-each-ref", "--format=%(refname) %(objectname) %(committerdate:unix)", prefix
            ).decode()
            for line in listing.splitlines():
                ref, commit, date = [*line.split(" "), "", ""][:3]
                name = ref.removeprefix(prefix)
                stamp = int(date) if date.isdigit() else 0
                # someone with both (a laptop, then a cloud session): the newer snapshot
                if MEMBER_NAME.match(name) and commit and (name not in found or stamp > when[name]):
                    found[name], when[name] = commit, stamp
        return found

    def read(self, commit: str) -> dict[str, Any]:
        return self.read_signed(commit)[0]

    def read_signed(self, commit: str) -> tuple[dict[str, Any], bytes, bytes | None]:
        """The snapshot in *commit*, its bytes as signed, and its signature (``None``: unsigned)."""
        spec = f"{commit}:{SNAPSHOT}"
        size = int(self.git("cat-file", "-s", spec).decode().strip() or 0)
        if size > MAX_SNAPSHOT_BYTES:
            raise SyncError(f"snapshot {commit[:7]} is too large ({size} bytes)")
        raw = self.git("cat-file", "blob", spec)
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise SyncError(f"snapshot {commit[:7]} is not a JSON object")
        try:
            signature: bytes | None = self.git("cat-file", "blob", f"{commit}:{SIGNATURE}")[:4096]
        except SyncError:
            signature = None
        return data, raw, signature


# --------------------------------------------------------------------------- what one member shares


def export(client: Client, me: str, state: dict[str, Any], now: float) -> dict[str, Any]:
    """This member's work as a snapshot. *state* keeps the event cursor and recent edits and messages."""
    status = client.status()
    sessions = [
        {k: s.get(k) for k in ("id", "agent", "branch", "focus", "status")}
        for s in status.get("sessions", [])
        if s.get("member_name") == me and s.get("status") in ("active", "idle")
    ]
    intents = [
        {k: i.get(k) for k in ("id", "session_id", *INTENT_FIELDS)}
        for i in status.get("intents", [])
        if i.get("member_name") == me and not i.get("implicit") and i.get("status") in OPEN
    ]
    claims = [
        {k: c.get(k) for k in ("id", "session_id", "pattern", "symbol", "mode", "reason", "expires_at")}
        for c in status.get("claims", [])
        if c.get("member_name") == me and c.get("source") in SHARED_CLAIM_SOURCES and not c.get("released_at")
    ]
    workspaces = [
        {k: w.get(k) for k in ("key", "branch", "base_ref", "base_commit", "head", "files")}
        for w in client.workspaces()
        if w.get("member_name") == me
    ]
    edits, messages = _recent_activity(client, me, state, now)
    return {
        "format": FORMAT,
        "ensemble": __version__,
        "member": me,
        "machine": machine_id(),
        "key": signing.public_key(),
        "project": client.project_id,
        "at": now,
        "sessions": sessions,
        "intents": intents,
        "claims": claims,
        "workspaces": workspaces,
        "edits": edits,
        "messages": messages,
    }


def _recent_activity(
    client: Client, me: str, state: dict[str, Any], now: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cursor = int(state.get("event_cursor", 0))
    edits: list[dict[str, Any]] = list(state.get("edits", []))
    messages: list[dict[str, Any]] = list(state.get("messages", []))
    for _ in range(20):  # at most 10 000 events a round
        batch = client.events(after=cursor, limit=500)
        if cursor == 0 and batch:  # the first time: the latest events only, oldest first
            batch.sort(key=lambda e: int(e["id"]))
        for event in batch:
            cursor = max(cursor, int(event["id"]))
            if event.get("actor") != me:
                continue
            payload = event.get("payload") or {}
            if event.get("type") == "edit":
                edits.append(
                    {
                        "event": int(event["id"]),
                        "session_id": payload.get("session_id"),
                        "path": payload.get("path"),
                        "symbols": payload.get("symbols") or [],
                        "tool": payload.get("tool"),
                        "lines_added": int(payload.get("lines_added") or 0),
                        "lines_removed": int(payload.get("lines_removed") or 0),
                        "at": float(event.get("created_at") or now),
                        # what the file imports and which of its definitions changed shape: how teammates
                        # learn that a function they call is changing, which git merges silently
                        **({"imports": payload["imports"]} if isinstance(payload.get("imports"), list) else {}),
                        **({"interface": payload["interface"]} if payload.get("interface") else {}),
                        **({"merging": True} if payload.get("merging") is True else {}),
                    }
                )
            elif event.get("type") == "message":
                messages.append(
                    {
                        "event": int(event["id"]),
                        "to": payload.get("to"),
                        "body": payload.get("body") or "",
                        "at": float(event.get("created_at") or now),
                    }
                )
        if len(batch) < 500:
            break
    state["event_cursor"] = cursor
    state["edits"] = [e for e in edits if now - e["at"] <= EDIT_WINDOW][-200:]
    state["messages"] = [m for m in messages if now - m["at"] <= MESSAGE_WINDOW][-50:]
    return state["edits"], state["messages"]


def digest(snapshot: Mapping[str, Any]) -> str:
    """What changed, ignoring when it was taken and its place in the sequence."""
    stable = {k: v for k, v in snapshot.items() if k not in ("at", "seq")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, default=str).encode()).hexdigest()


# --------------------------------------------------------------------------- mirroring a teammate here


@dataclass
class Mirror:
    """One teammate's copy on this machine's server, and what of theirs was mirrored already."""

    token: str = ""
    project: str = ""
    commit: str = ""
    sessions: dict[str, str] = field(default_factory=dict)
    intents: dict[str, str] = field(default_factory=dict)
    intent_hashes: dict[str, str] = field(default_factory=dict)
    claims: dict[str, str] = field(default_factory=dict)
    workspaces: dict[str, str] = field(default_factory=dict)
    edit_cursor: int = 0
    message_cursor: int = 0
    seen_at: float = 0.0
    """The time in their latest snapshot, by their clock."""
    seen_seq: int = 0
    """The sequence number of their latest snapshot (0: none had one): an older one is a replay."""
    offset: float | None = None
    """This machine's clock minus theirs, measured on a snapshot known to be fresh: clocks differ, and a
    teammate whose clock runs behind must not look away."""
    key: str = ""
    """The public key their snapshots are signed with, pinned the first time (``""``: unsigned so far)."""
    key_source: str = ""
    """``committed`` (listed in ``.ensemble/keys/<name>.pub``) or ``first use``."""
    error: str = ""

    @classmethod
    def load(cls, raw: Mapping[str, Any]) -> Mirror:
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        return cls(**known)

    def dump(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    def forget_work(self) -> None:
        """Their server started over (new project id): ids and cursors from before mean nothing now."""
        self.sessions, self.intents, self.intent_hashes, self.claims, self.workspaces = {}, {}, {}, {}, {}
        self.edit_cursor = self.message_cursor = 0


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def mirror(
    client: Client,
    me: str,
    mirror: Mirror,
    snap: Mapping[str, Any],
    now: float,
    stale: bool | None = None,
    age: float | None = None,
) -> None:
    """Make this machine's server show the teammate's work as *snap* describes it.

    *stale*: the snapshot sat on the remote so long that its sessions are over. *age*: how long ago it was
    taken, in this machine's time. ``None`` judges both by the snapshot's own time, which is the teammate's
    clock (see :meth:`Syncer._mirror_one`)."""
    if snap.get("project") != mirror.project:
        mirror.forget_work()
        mirror.project = str(snap.get("project") or "")
    taken = float(snap.get("at") or 0)
    if age is None:
        age = max(0.0, now - taken)
    if stale is None:
        stale = age > STALE

    # sessions: live ones copied (an idle one stays idle); gone or stale ones ended
    remote_sessions = {} if stale else {str(s["id"]): s for s in snap.get("sessions", []) if s.get("id")}
    for rid, s in remote_sessions.items():
        local = mirror.sessions.get(rid)
        if local is None:
            local = str(
                client.upsert_session(
                    external_id=f"sync:{rid}"[:200],
                    agent=str(s.get("agent") or "other"),
                    branch=s.get("branch"),
                    focus=s.get("focus"),
                )["id"]
            )
            mirror.sessions[rid] = local
        with contextlib.suppress(ApiError):
            client.heartbeat(local, status="idle" if s.get("status") == "idle" else "active", focus=s.get("focus"))
    for rid in [r for r in mirror.sessions if r not in remote_sessions and not r.startswith("_")]:
        with contextlib.suppress(ApiError):
            client.end_session(mirror.sessions[rid])
        del mirror.sessions[rid]

    # intents: declared (so overlaps are reported here, as on a shared server), updated, then finished
    remote_intents = {str(i["id"]): i for i in snap.get("intents", []) if i.get("id") and i.get("title")}
    for rid, i in remote_intents.items():
        fields = {k: i.get(k) for k in INTENT_FIELDS}
        fields["scope"] = list(fields.get("scope") or [])
        fields["symbols"] = list(fields.get("symbols") or [])
        session = mirror.sessions.get(str(i.get("session_id") or ""))
        local = mirror.intents.get(rid)
        if local is None:
            made = client.declare_intent(
                session_id=session,
                title=fields["title"],
                description=fields.get("description") or "",
                scope=fields["scope"],
                symbols=fields["symbols"],
            )
            local = mirror.intents[rid] = str(made["intent"]["id"])
            if fields.get("status") not in (None, "active"):
                client.update_intent(local, status=fields["status"])
        elif mirror.intent_hashes.get(rid) != _hash(fields):
            client.update_intent(local, **{k: v for k, v in fields.items() if v is not None})
        mirror.intent_hashes[rid] = _hash(fields)
    for rid in [r for r in mirror.intents if r not in remote_intents]:
        with contextlib.suppress(ApiError):  # done, abandoned or gone: finished here too
            client.update_intent(mirror.intents[rid], status="done")
        mirror.intents.pop(rid)
        mirror.intent_hashes.pop(rid, None)

    # claims: taken for what remains of them; released when theirs is gone
    remote_claims = {str(c["id"]): c for c in snap.get("claims", []) if c.get("id") and c.get("pattern")}
    for rid, c in remote_claims.items():
        if rid in mirror.claims:
            continue
        left = (float(c.get("expires_at") or 0) - taken) / 60
        if left < 1:
            continue
        made = client.claim(
            session_id=mirror.sessions.get(str(c.get("session_id") or "")),
            patterns=[c["pattern"]],
            symbol=c.get("symbol"),
            mode=c.get("mode") or "soft",
            reason=c.get("reason"),
            ttl_minutes=min(left, 7 * 24 * 60),
        )
        if made.get("claims"):
            mirror.claims[rid] = str(made["claims"][0]["id"])
    gone = [mirror.claims.pop(r) for r in list(mirror.claims) if r not in remote_claims]
    if gone:
        with contextlib.suppress(ApiError):
            client.release(claim_ids=gone)

    # unmerged work: merge conflicts are predicted against it here
    remote_ws = {}
    for w in snap.get("workspaces", []):
        key = WORKSPACE_KEY.sub("-", f"sync-{w.get('key') or ''}")[:100]
        remote_ws[key] = w
    for key, w in remote_ws.items():
        body = {k: w.get(k) for k in ("branch", "base_ref", "base_commit", "head")}
        body.update(files=w.get("files") or {}, host="", root="")
        if mirror.workspaces.get(key) != _hash(body):
            client.report_workspace(key, body)
            mirror.workspaces[key] = _hash(body)
    for key in [k for k in mirror.workspaces if k not in remote_ws]:
        with contextlib.suppress(ApiError):
            client.remove_workspace(key)
        del mirror.workspaces[key]

    # recent edits: recorded again here (they notify whoever they affect, and take the edit leases)
    for e in sorted(snap.get("edits", []), key=lambda e: int(e.get("event") or 0)):
        event = int(e.get("event") or 0)
        if event <= mirror.edit_cursor or not e.get("path"):
            continue
        mirror.edit_cursor = event
        # dated when it was made, not when this machine fetched it (measured: a cloud session told its agent
        # that a session gone for 7 hours had edited the file "just now")
        edit_age = max(0.0, taken - float(e.get("at") or 0)) + age
        if edit_age > EDIT_WINDOW:
            continue
        session = mirror.sessions.get(str(e.get("session_id") or "")) or _edit_session(client, mirror)
        extra: dict[str, Any] = {}
        if isinstance(e.get("imports"), list):
            extra["imports"] = [str(i) for i in e["imports"]][:200]
        if isinstance(e.get("interface"), list):
            extra["interface"] = list(e["interface"])[:10]
        if e.get("merging") is True:
            extra["merging"] = True
        client.record_edit(
            session_id=session,
            path=e["path"],
            symbols=list(e.get("symbols") or []),
            tool=e.get("tool"),
            lines_added=int(e.get("lines_added") or 0),
            lines_removed=int(e.get("lines_removed") or 0),
            age=round(edit_age, 3),
            **extra,
        )

    # messages to this member (or everyone)
    for m in sorted(snap.get("messages", []), key=lambda m: int(m.get("event") or 0)):
        event = int(m.get("event") or 0)
        if event <= mirror.message_cursor:
            continue
        mirror.message_cursor = event
        if m.get("to") in (me, "all") and m.get("body"):
            client.send_message(me, str(m["body"]))


def _edit_session(client: Client, mirror: Mirror) -> str:
    """A session for edits whose own session has ended (edits always belong to one)."""
    local = mirror.sessions.get("_edits")
    if local is None:
        local = str(client.upsert_session(external_id="sync:edits", agent="other")["id"])
        mirror.sessions["_edits"] = local
    return local


# --------------------------------------------------------------------------- a round


@dataclass
class Report:
    published: bool = False
    teammates: dict[str, str] = field(default_factory=dict)
    """Member name → what happened to their snapshot this round (``mirrored``, ``unchanged``, an error)."""
    problems: list[str] = field(default_factory=list)


class Syncer:
    """One checkout's git sync: :meth:`round` publishes, fetches and mirrors."""

    def __init__(
        self,
        cfg: Config,
        root: str,
        remote: str = "origin",
        *,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not cfg.complete:
            raise SyncError("this checkout has no Ensemble credentials: run `ensemble up`")
        self.cfg = cfg
        self.me = cfg.member
        self.client = Client.from_config(cfg, timeout=10.0)
        self.transport = transport or Transport(root, remote)
        self.clock = clock

    def round(self, *, force_publish: bool = False, wait: float = 0.0) -> Report:
        """One sync: publish if anything changed (or :data:`KEEPALIVE` passed), then mirror teammates.
        With *wait*, a round already running on this machine is waited for, up to that many seconds."""
        with _locked(self.cfg.project_id, wait) as got:
            if not got:  # another checkout of this project on this machine is mid-round
                return Report(problems=["another sync is running"])
            state = load_state(self.cfg.project_id)
            report = Report()
            try:
                self._publish(state, report, force_publish)
                self._mirror_all(state, report)
            finally:
                state["last_round"] = self.clock()
                state["problems"] = report.problems
                _write_private(state_path(self.cfg.project_id), state)
            return report

    def _publish(self, state: dict[str, Any], report: Report, force: bool) -> None:
        now = self.clock()
        mine = state.setdefault("mine", {})
        snapshot = export(self.client, self.me, mine, now)
        changed = digest(snapshot) != mine.get("digest")
        if not (force or changed or now - float(mine.get("published_at", 0)) >= KEEPALIVE):
            return
        # replays are told by this number, not by the time: it only grows, even when the clock is set back,
        # and starting from the time it stays ahead of snapshots from before a reinstall
        snapshot["seq"] = max(int(mine.get("seq") or 0) + 1, int(now * 1000))
        payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        signature = signing.sign(payload)
        if signature is None:
            report.problems.append(
                "your work is shared unsigned, so teammates can't tell it from someone posing as you: "
                "install OpenSSH's ssh-keygen (8.1 or newer)"
            )
        try:
            mine["commit"] = self.transport.publish(self.me, payload, signature)
        except SyncError as error:
            report.problems.append(f"sharing your work failed: {error}")
            mine["error"] = str(error)
            return
        mine.update(digest=digest(snapshot), published_at=now, seq=snapshot["seq"], error="")
        report.published = True

    def _mirror_all(self, state: dict[str, Any], report: Report) -> None:
        try:
            refs = self.transport.fetch()
        except SyncError as error:
            report.problems.append(f"fetching teammates' work failed: {error}")
            return
        now = self.clock()
        fresh = 0 <= now - float(state.get("last_fetch") or -1e18) <= STALE
        state["last_fetch"] = now
        mirrors = state.setdefault("mirrors", {})
        machine = machine_id()
        for name, commit in sorted(refs.items()):
            if name == self.me:
                snap_machine = self._machine_of(commit)
                if snap_machine and snap_machine != machine:
                    report.problems.append(
                        f"someone else also syncs as {name!r}: pick another name here with `ensemble up --as NAME`"
                    )
                elif (mine_keys := committed_keys(self.transport, name)) is not None and (
                    signing.public_key() not in mine_keys
                ):
                    report.problems.append(
                        f"this machine's key isn't in {KEYS_DIR}/{name}.pub, so teammates ignore your work: "
                        "run `ensemble sync --key`, then commit the file and merge it"
                    )
                elif state.get("mine", {}).get("commit") not in (None, commit):
                    report.problems.append(
                        f"the snapshot on your ref ({REF_PREFIX}{name}) was not written by this machine; your "
                        "next round replaces it, but someone who can push to the repository may be posing as you"
                    )
                continue
            m = Mirror.load(mirrors.get(name) or {})
            try:
                report.teammates[name] = self._mirror_one(name, commit, m, fresh=fresh)
            except (SyncError, ApiError, ValueError, KeyError, TypeError, AttributeError) as error:
                # a teammate's snapshot of the wrong shape (signed, so theirs) stops their mirror, nobody else's
                m.error = str(error)[:300]
                if isinstance(error, Untrusted):
                    report.problems.append(m.error)
                report.teammates[name] = f"failed: {m.error}"
                log.warning("mirroring %s failed: %s", name, error)
            mirrors[name] = m.dump()

    def _machine_of(self, commit: str) -> str:
        try:
            return str(self.transport.read(commit).get("machine") or "")
        except (SyncError, ValueError):
            return ""

    def _mirror_one(self, name: str, commit: str, m: Mirror, fresh: bool = False) -> str:
        """*fresh*: this machine fetched less than :data:`STALE` ago, so a commit new since then was pushed
        since then, whatever the time in it says."""
        now = self.clock()
        if commit == m.commit:
            return "unchanged"  # a machine that stopped syncing: its sessions go idle here, as on a server
        snap, raw, signature = self.transport.read_signed(commit)
        if int(snap.get("format") or 0) > FORMAT:
            raise SyncError(f"{name} uses a newer Ensemble ({snap.get('ensemble')}): run `ensemble update`")
        if snap.get("member") != name:
            raise SyncError(f"the snapshot on {name}'s ref names {snap.get('member')!r}")
        authenticate(name, m, snap, raw, signature, committed_keys(self.transport, name))
        client = self._teammate(name, m)
        taken = float(snap.get("at") or 0)
        if fresh:
            m.offset = now - taken
        age = max(0.0, now - taken - (m.offset or 0.0))
        stale = not fresh and age > STALE
        mirror(client, self.me, m, snap, now, stale=stale, age=age)
        m.commit, m.error = commit, ""
        m.seen_at = taken
        if isinstance(snap.get("seq"), int) and not isinstance(snap.get("seq"), bool):
            m.seen_seq = int(snap["seq"])
        return "mirrored"

    def _teammate(self, name: str, m: Mirror) -> Client:
        if m.token:
            return Client(self.cfg.server, self.cfg.project_id, m.token)
        code = join_code(self.cfg.server, self.cfg.project_id)
        try:
            joined = Client(self.cfg.server).join(self.cfg.project_id, code, name)
        except ApiError as error:
            if error.status == 409:
                raise SyncError(
                    f"{name!r} is already a member of this machine's project, so their work can't be mirrored "
                    "into it; they (or you) should sync under another name (`ensemble up --as NAME`)"
                ) from None
            raise
        m.token = str(joined["token"])
        return Client(self.cfg.server, self.cfg.project_id, m.token)


def key_path(root: str, name: str) -> str:
    return os.path.join(root, KEYS_DIR, f"{name}.pub")


def parse_keys(text: str) -> list[str]:
    """``ssh-ed25519 AAAA…`` keys in a ``.pub`` file (comments dropped), in order."""
    keys = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == "ssh-ed25519" and " ".join(fields[:2]) not in keys:
            keys.append(" ".join(fields[:2]))
    return keys


def committed_keys(transport: Transport, name: str) -> list[str] | None:
    """The keys committed for *name* in this checkout's HEAD; ``None`` when there is no such file (an
    uncommitted edit doesn't count: keys are trusted once reviewed and merged, like code)."""
    try:
        text = transport.git("show", f"HEAD:{KEYS_DIR}/{name}.pub").decode(errors="replace")
    except SyncError:
        return None
    return parse_keys(text)


def authenticate(
    name: str,
    m: Mirror,
    snap: Mapping[str, Any],
    raw: bytes,
    signature: bytes | None,
    committed: list[str] | None = None,
) -> None:
    """Raise :class:`Untrusted` unless the snapshot comes from a machine allowed to write *name*'s ref.

    With keys committed for *name* (``.ensemble/keys/<name>.pub``), only those count. Without, the first
    signed snapshot seen for a name pins its key (trust on first use), and from then on a snapshot must
    be signed by it. Either way, a snapshot older than the last one mirrored is a replay. Unsigned
    snapshots are taken only from a name that never signed and has no committed key (an older Ensemble,
    or a machine without ssh-keygen)."""
    key = str(snap.get("key") or "")
    if committed is not None:
        if not (signature and key in committed and signing.verify(raw, signature, key) is not False):
            raise Untrusted(
                f"a snapshot on {name}'s ref isn't signed by a key in {KEYS_DIR}/{name}.pub, so it was ignored. "
                f"If {name} has a new machine, they add its key there (`ensemble sync --key`) and the change "
                "is merged; if not, someone who can push to the repository may be posing as them"
            )
    elif m.key:
        valid = bool(signature) and key == m.key and signing.verify(raw, signature or b"", m.key) is not False
        if not valid:
            raise Untrusted(
                f"a snapshot on {name}'s ref was not signed by the machine {name} synced from before, so it "
                f"was ignored. If {name} moved to another machine or reinstalled, run `ensemble sync --trust "
                f"{name}` (or have them commit their key: `ensemble sync --key`); if not, someone who can push "
                "to the repository may be posing as them"
            )
    elif signature and key and signing.verify(raw, signature, key) is False:
        raise Untrusted(f"the snapshot on {name}'s ref has a signature that doesn't match it, so it was ignored")
    seq = snap.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int):
        seq = None
    if m.key and (
        (seq is not None and seq <= m.seen_seq and m.seen_seq)
        or (seq is None and (m.seen_seq or float(snap.get("at") or 0) < m.seen_at))
    ):
        raise Untrusted(f"an older snapshot of {name}'s was pushed again (a replay?), so it was ignored")
    if signature and key:
        m.key, m.key_source = key, "committed" if committed is not None else "first use"


def publish_key(root: str, name: str) -> tuple[str, bool]:
    """Add this machine's key to ``.ensemble/keys/<name>.pub`` (to be committed); returns the file and
    whether it changed."""
    key = signing.public_key()
    if key is None:
        raise SyncError("can't make a signing key: install OpenSSH's ssh-keygen (8.1 or newer)")
    path = key_path(root, name)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    if key in parse_keys(text):
        return path, False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        if text and not text.endswith("\n"):
            f.write("\n")
        f.write(f"{key} {name}@{machine_id()}\n")
    return path, True


def trust(project_id: str, name: str) -> bool:
    """Forget the key pinned for *name*, so their next snapshot pins a new one. False if *name* is unknown."""
    with _locked(project_id, wait=GIT_TIMEOUT) as got:
        if not got:
            raise SyncError("another sync is running; try again")
        state = load_state(project_id)
        raw = (state.get("mirrors") or {}).get(name)
        if not isinstance(raw, dict):
            return False
        raw.update(key="", key_source="", commit="", error="")
        _write_private(state_path(project_id), state)
        return True


@contextlib.contextmanager
def _locked(project_id: str, wait: float = 0.0) -> Any:
    """One round at a time per project on this machine (several checkouts' daemons share one project)."""
    path = os.path.join(data_home(), "sync", f"{project_id}.lock")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + wait
    try:
        while True:
            if try_lock(fd):
                break
            if time.monotonic() >= deadline:
                yield False
                return
            time.sleep(0.1)
        yield True
    finally:
        os.close(fd)


def sync_remote(cfg: Config, root: str) -> str | None:
    """The remote to sync through: git sync is on here (``.ensemble/team.json``) and the server is this
    machine's own. ``None`` otherwise."""
    team = team_settings(root)
    local = urllib.parse.urlsplit(cfg.server).hostname in ("127.0.0.1", "localhost", "::1")
    return team["remote"] if team and local else None


def session_round(cfg: Config, root: str) -> Report | None:
    """At a session's start: share it and fetch teammates' work now, so the briefing is current (the
    daemon's loop only starts with the session). Bounded by :data:`SESSION_TIMEOUT`; never raises."""
    remote = sync_remote(cfg, root)
    if remote is None:
        return None
    try:
        syncer = Syncer(cfg, root, remote, transport=Transport(root, remote, timeout=SESSION_TIMEOUT))
        return syncer.round(force_publish=True, wait=SESSION_TIMEOUT / 2)
    except Exception as error:  # the briefing must still come
        log.warning("git sync at session start failed: %s", error)
        return None


def describe(state: Mapping[str, Any], now: float) -> list[str]:
    """Lines for ``ensemble status`` / ``doctor``: when it last ran, and each teammate seen."""
    last = state.get("last_round")
    if not last:
        return ["git sync: not run yet (it runs while an agent works here; `ensemble sync` runs it now)"]
    lines = [f"git sync: last round {_ago(now - float(last))} ago"]
    for name, raw in sorted((state.get("mirrors") or {}).items()):
        m = Mirror.load(raw)
        seen = f"work from {_ago(now - m.seen_at - (m.offset or 0.0))} ago" if m.seen_at else "nothing yet"
        unsigned = " (unsigned)" if m.seen_at and not m.key else ""
        if m.key:
            unsigned = " (key committed)" if m.key_source == "committed" else " (key pinned on first use)"
        lines.append(f"  {name}: {seen}{unsigned}" + (f" (error: {m.error})" if m.error else ""))
    lines += [f"  problem: {p}" for p in state.get("problems") or []]
    return lines


def _ago(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f"{int(seconds)} s"
    if seconds < 5400:
        return f"{int(seconds // 60)} min"
    return f"{int(seconds // 3600)} h"
