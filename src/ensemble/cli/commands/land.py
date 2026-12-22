"""``ensemble land``: land your committed work, one teammate at a time.

1. **Wait for the turn** (:mod:`ensemble.client.landing`): while a teammate lands, ``land`` waits and
   says who it waits for; a turn that expired is taken over.
2. **Rebase** on the latest ``origin/<target>``. A conflict stops here, with the files to resolve; the
   turn is given back so nobody waits on you meanwhile.
3. **Check** that the change adds no calls to a function a teammate removed or renamed on the remote
   (Ensemble told you about it; git would merge the two without a conflict; while it is still there,
   only a warning), and that nothing teammates landed
   meanwhile imports a file the change touches: the tests run next may not reach their code, so ``land``
   stops once, names the files, and goes on when run again.
   When the team asks for it (``approve_interfaces`` in ``.ensemble/team.json``), a change to a function
   other files use goes out only once a person has approved it (:mod:`ensemble.client.approvals`).
4. **Test** with the team's command (``.ensemble/team.json`` → ``land.test``, or ``--test``).
5. **Push**, and give the turn back. A push refused because someone pushed without ``land`` starts
   again from step 2.

Exit codes say what to do next: 0 landed (or nothing to land), 3 resolve the conflict, 4 fix the tests,
5 the turn didn't come in time, 6 agree on the removed function first, 7 check the teammates' code that
uses your change, 8 a person must approve an interface change. 2 is an error in the setup.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from ...client import approvals, git, ledger
from ...client.config import load_config
from ...client.landing import (
    DEFAULT_TEST_TIMEOUT,
    DEFAULT_TTL,
    TEAM_FILE,
    LandingLock,
    Turn,
    land_settings,
    save_land_settings,
)
from ...codeintel import imports
from ...daemon import gitsync
from ...domain import OPEN_INTENT_STATUSES
from ...humanize import ago
from ...paths import REPO_CONFIG_DIR, matches
from ..context import CliError, project_root
from ..output import done, me, out, style
from . import Registry

LANDED, CONFLICT, TESTS_FAILED, NO_TURN, REMOVED_IN_USE, USES_YOUR_CHANGE, NEEDS_APPROVAL = 0, 3, 4, 5, 6, 7, 8
MAX_INCOMING = 500
"""At most this many files teammates landed meanwhile are read for imports."""
CHECKED_FILE = "ensemble-land-checked"
"""In the git dir: the upstream commit whose incoming users of the change were already shown."""
POLL: float = 5.0
ATTEMPTS = 3
REMOVED_WINDOW = 24 * 3600.0
TAIL_LINES = 40


def register(r: Registry) -> None:
    p = r.add("land", land, "land your commits: wait your turn, rebase, test, push (one teammate at a time)")
    p.add_argument("--onto", metavar="BRANCH", help="the branch to land on (default: this branch's upstream)")
    p.add_argument("--test", metavar="CMD", help="test command to run after the rebase (default: team.json)")
    p.add_argument("--save", action="store_true", help="save --test as the team's command in .ensemble/team.json")
    p.add_argument("--no-test", action="store_true", help="skip the tests this once")
    p.add_argument("--wait", type=float, default=600.0, metavar="SECONDS", help="longest wait for the turn (600)")
    p.add_argument("--force", action="store_true", help="land even if it calls a function a teammate is removing")


# --------------------------------------------------------------------------- git in the user's own checkout


class _Git:
    """git as the user (their identity and hooks), in *root*."""

    def __init__(self, root: str) -> None:
        self.root = root
        self.env = {**gitsync.network_env(root, batch=False), "GIT_EDITOR": "true"}

    def run(self, *args: str, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["git", *args],
                cwd=self.root,
                env=self.env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            why = f"no answer within {int(timeout)} s (is the remote reachable?)"
            return subprocess.CompletedProcess(["git", *args], 124, "", why)

    def ok(self, *args: str) -> str:
        done_ = self.run(*args)
        if done_.returncode != 0:
            lines = (done_.stderr or done_.stdout).strip().splitlines()
            raise CliError(f"git {' '.join(args[:2])} failed: {lines[-1] if lines else done_.returncode}")
        return done_.stdout


def _git_dir(g: _Git) -> str:
    return g.ok("rev-parse", "--absolute-git-dir").strip()


def _mid_operation(g: _Git) -> str | None:
    marks = {"rebase-merge": "a rebase", "rebase-apply": "a rebase", "MERGE_HEAD": "a merge"}
    git_dir = _git_dir(g)
    return next((what for mark, what in marks.items() if os.path.exists(os.path.join(git_dir, mark))), None)


def _target(g: _Git, onto: str | None, remote: str) -> str:
    if onto:
        return onto.removeprefix(f"{remote}/")
    upstream = g.run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").stdout.strip()
    if upstream.startswith(f"{remote}/"):
        return upstream.removeprefix(f"{remote}/")
    head = g.run("symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD").stdout.strip()
    return head.removeprefix(f"{remote}/") if head else "main"


# --------------------------------------------------------------------------- the command


LEDGER_FILES = 200
"""At most this many of a landing's files go in the local ledger."""


def land(a: argparse.Namespace) -> int:
    """Land, and note in the local ledger how it ended (``ensemble report``): the files, any conflicts."""
    landing: dict[str, Any] = {}
    code = _land(a, landing)
    if "files" in landing:
        ledger.record(landing.pop("root"), {"kind": "land", "code": code, **landing})
    return code


def _land(a: argparse.Namespace, landing: dict[str, Any]) -> int:
    root = project_root(git.toplevel(".") or ".")
    g = _Git(root)
    if g.run("rev-parse", "--git-dir").returncode != 0:
        raise CliError("not a git repository")
    team = gitsync.team_settings(root)
    remote = team["remote"] if team else "origin"
    if g.run("remote", "get-url", remote).returncode != 0:
        raise CliError(f"this repo has no remote {remote!r} to land on")
    busy = _mid_operation(g)
    if busy:
        raise CliError(
            f"{busy} is under way: finish it (resolve, `git add`, `git rebase --continue`) or abort it, then "
            f"run `{me()} land` again"
        )
    if g.ok("status", "--porcelain", "--untracked-files=no").strip():
        raise CliError("you have uncommitted changes: commit them (or stash them), then land")
    branch = g.run("symbolic-ref", "--short", "HEAD").stdout.strip()
    if not branch:
        raise CliError("HEAD is detached: check out the branch you want to land")

    settings = land_settings(root)
    test = a.test or settings.get("test")
    if a.save:
        if not a.test:
            raise CliError("--save needs --test CMD")
        path = save_land_settings(root, test=a.test)
        done(f"Saved the team's test command in {os.path.relpath(path, root)}: commit it so everyone lands with it")
    if a.no_test:
        test = None
    timeout = float(settings.get("timeout") or DEFAULT_TEST_TIMEOUT)

    target = _target(g, a.onto, remote)
    cfg = load_config(root)
    member = cfg.member or g.run("config", "user.name").stdout.strip() or "someone"
    lock = LandingLock(gitsync.Transport(root, remote), member)

    g.ok("fetch", "--quiet", remote, target)
    ahead = int(g.ok("rev-list", "--count", f"{remote}/{target}..HEAD").strip() or 0)
    if ahead == 0:
        out(f"Nothing to land: {branch} has no commits that {remote}/{target} doesn't.")
        return LANDED

    files = g.ok("diff", "--name-only", f"{remote}/{target}...HEAD").split("\n")
    landing.update(root=root, files=[f for f in files if f][:LEDGER_FILES])
    if not _take_turn(lock, a.wait, timeout + 300 if test else DEFAULT_TTL):
        return NO_TURN
    try:
        for attempt in range(1, ATTEMPTS + 1):
            base = g.ok("merge-base", "HEAD", f"{remote}/{target}").strip()
            code = _rebase(g, remote, target, landing)
            if code is not None:
                return code
            if not a.force:
                code = _check_removed(g, cfg, remote, target)
                if code is None:
                    code = _check_incoming(g, remote, target, base)
                if code is not None:
                    return code
            code = _check_approved(g, remote, target)  # --force never skips a person's approval
            if code is not None:
                return code
            if test:
                code = _test(root, test, timeout)
                if code is not None:
                    return code
            before = g.ok("rev-parse", f"{remote}/{target}").strip()
            pushed = _push(g, remote, branch, target)
            if pushed:
                commits = int(g.ok("rev-list", "--count", f"{remote}/{target}@{{1}}..{remote}/{target}").strip() or 0)
                head = g.ok("rev-parse", "--short", "HEAD").strip()
                where = f"{remote}/{target}" if branch == target else f"{remote}/{branch}"
                done(f"Landed {commits or ahead} commit{'s' if (commits or ahead) != 1 else ''} on {where} ({head})")
                if branch != target:
                    out(f"  {branch} is rebased on {remote}/{target} and pushed: open or update its pull request.")
                else:
                    _finish_intents(g, cfg, before, head)
                return LANDED
            if attempt < ATTEMPTS:
                out(style.yellow(f"! {remote}/{target} moved while you landed (someone pushed without `land`); again"))
        raise CliError(f"{remote}/{target} kept moving; try `{me()} land` again in a minute")
    finally:
        lock.release()


def _take_turn(lock: LandingLock, wait: float, ttl: float) -> bool:
    deadline = time.monotonic() + wait
    told: tuple[str, str] | None = None
    while True:
        try:
            held = lock.acquire(ttl)
        except gitsync.SyncError as error:
            raise CliError(f"can't take the landing turn on the remote: {error}") from None
        if held is None:
            return True
        if (held.member, held.commit) != told:
            out(f"Waiting for {style.bold(held.member)} to finish landing (started {_since(held)}) …")
            told = (held.member, held.commit)
        if time.monotonic() >= deadline:
            out(
                style.yellow(
                    f"! {held.member} is still landing after {int(wait)} s. Try again later, or wait longer with "
                    f"`{me()} land --wait 1800`. A turn that crashed frees itself in {int(DEFAULT_TTL / 60)} min."
                )
            )
            return False
        time.sleep(POLL)


def _since(held: Turn) -> str:
    return ago(held.at) if held.at else "a while ago"


def _rebase(g: _Git, remote: str, target: str, landing: dict[str, Any]) -> int | None:
    g.ok("fetch", "--quiet", remote, target)
    rebased = g.run("rebase", f"{remote}/{target}", timeout=600)
    if rebased.returncode == 0:
        return None
    conflicted = g.run("diff", "--name-only", "--diff-filter=U").stdout.split()
    if not conflicted:  # it failed for another reason: put things back as they were
        g.run("rebase", "--abort")
        raise CliError(f"git rebase failed: {(rebased.stderr or rebased.stdout).strip().splitlines()[-1:]}")
    landing["conflicted"] = conflicted[:LEDGER_FILES]
    out(style.red(f"✗ Rebasing on {remote}/{target} conflicts in:"))
    for path in conflicted[:20]:
        out(f"    {path}")
    out(
        f"  Resolve them keeping both sides' intent, `git add` them, `git rebase --continue`, run the tests, then "
        f"`{me()} land` again. (`git rebase --abort` goes back.) The landing turn is free meanwhile."
    )
    return CONFLICT


def _finish_intents(g: _Git, cfg: Any, before: str, head: str) -> None:
    """Mark done this member's open intents that the landing covers: those with no files, or with files
    the landed commits changed. (``complete_intent`` is then only for a handoff note.)"""
    if not cfg.complete:
        return
    from ...client import Client  # noqa: PLC0415 (only with an Ensemble project)

    try:
        client = Client.from_config(cfg, timeout=5.0)
        landed = g.ok("diff", "--name-only", f"{before}..HEAD").split()
        subjects = g.ok("log", "--format=%s", f"{before}..HEAD").strip().splitlines()
        mine = [
            i
            for i in client.list_intents()
            if i.get("member_name") == cfg.member and i.get("status") in OPEN_INTENT_STATUSES
        ]
        for intent in mine:
            scope = intent.get("scope") or []
            if scope and not any(matches(pattern, path) for pattern in scope for path in landed):
                continue
            note = f"Landed {head}: " + "; ".join(subjects[:3]) + ("; …" if len(subjects) > 3 else "")
            client.update_intent(intent["id"], status="done", handoff_note=intent.get("handoff_note") or note)
            out(f"  Marked done: {intent.get('title') or intent['id']}")
    except Exception:  # a courtesy: the landing itself already happened
        return


def _check_removed(g: _Git, cfg: Any, remote: str, target: str) -> int | None:
    """Refuse a change that adds calls to a function a teammate is removing (Ensemble's warnings)."""
    if not cfg.complete:
        return None
    from ...client import Client  # noqa: PLC0415 (only with an Ensemble project)

    try:
        notes = Client.from_config(cfg, timeout=5.0).notifications(include_delivered=True, limit=200)
    except Exception:  # the check is a courtesy: never stop a landing because the server is away
        return None
    now = time.time()
    removed: dict[str, str] = {}
    for note in notes:
        ref = note.get("ref") or {}
        if not isinstance(ref, dict) or now - float(note.get("created_at") or 0) > REMOVED_WINDOW:
            continue
        for change in ref.get("interface") or []:
            if (
                isinstance(change, dict)
                and change.get("kind", "removed" if change.get("after") is None else "") == "removed"
            ):
                symbol = str(change.get("symbol") or "").rsplit(".", 1)[-1]
                if symbol and ref.get("by") and ref.get("by") != cfg.member:
                    removed.setdefault(symbol, str(ref["by"]))
    if not removed:
        return None
    still_there = {s for s in removed if _defined_on(g, f"{remote}/{target}", s)}
    added = g.ok("diff", "--unified=0", f"{remote}/{target}", "HEAD").splitlines()
    uses: list[tuple[str, str]] = []
    path = ""
    for line in added:
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and path:
            uses += [(s, path) for s in removed if re.search(rf"\b{re.escape(s)}\b", line[1:])]
    if not uses:
        return None
    gone = sorted({(s, f) for s, f in uses if s not in still_there})
    if not gone:  # still on the remote: your calls work there, and their `land` will stop to check them
        out(style.yellow("! Your change calls code a teammate is removing or renaming, not landed yet:"))
        for symbol, file in sorted(set(uses))[:10]:
            out(f"    `{symbol}` in {file}: {removed[symbol]} is removing it")
        names = ", ".join(sorted({removed[s] for s, _ in uses}))
        out(f"  It still works on the remote, so this lands. Tell {names} about your calls so they update them.")
        return None
    out(style.red("✗ Your change adds calls to code a teammate removed or renamed on the remote:"))
    for symbol, file in gone[:10]:
        out(f"    `{symbol}` in {file}: {removed[symbol]} removed it")
    names = ", ".join(sorted({removed[s] for s, _ in gone}))
    out(
        f"  Git merges these without a conflict and the calls break. Ask {names} what replaces it "
        f"(`{me()} msg NAME ...` or the send_message tool), use that, commit, and land again. If it's "
        f"still there under that name: `{me()} land --force`."
    )
    return REMOVED_IN_USE


def _check_incoming(g: _Git, remote: str, target: str, base: str) -> int | None:
    """Stop once when files teammates landed since *base* import a file this change touches.

    Git merges such work without a conflict, and a test command that runs only the tests of the files
    you changed never reaches theirs. Shown once per upstream commit: running ``land`` again goes on.
    """
    upstream = g.ok("rev-parse", f"{remote}/{target}").strip()
    if not base or base == upstream:
        return None
    checked = Path(_git_dir(g)) / CHECKED_FILE
    if checked.is_file() and checked.read_text().strip() == upstream:
        return None
    mine = set(g.ok("diff", "--name-only", f"{remote}/{target}", "HEAD").split())
    if not mine:
        return None
    incoming = g.ok("diff", "--name-only", "--diff-filter=AM", base, upstream).split()
    users: list[tuple[str, str, list[str]]] = []
    for path in [p for p in incoming if p not in mine and imports.supported(p)][:MAX_INCOMING]:
        try:
            source = (Path(g.root) / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        used = sorted(set(imports.extract_imports(g.root, path, source)) & mine)
        if used:
            who = g.ok("log", "-1", "--format=%an", f"{base}..{upstream}", "--", path).strip()
            users.append((path, who or "a teammate", used))
    if not users:
        return None
    checked.write_text(upstream + "\n")
    out(style.red("✗ Teammates just landed code that imports files you changed; your tests may not reach it:"))
    for path, who, used in users[:10]:
        out(f"    {path} ({who}) imports {', '.join(used)}")
    if len(users) > 10:
        out(f"    and {len(users) - 10} more")
    out(
        f"  Your branch is rebased on {remote}/{target}, not pushed. Check their code still works with your "
        f"change: read it and run its tests (or the whole suite). Commit any fix, then `{me()} land` again: "
        "it won't stop for these again."
    )
    return USES_YOUR_CHANGE


def _team_setting(g: _Git, ref: str | None) -> bool:
    """``approve_interfaces`` in team.json at *ref* (``None``: the working tree)."""
    if ref is None:
        return bool(land_settings(g.root).get(approvals.SETTING))
    shown = g.run("show", f"{ref}:{REPO_CONFIG_DIR}/{TEAM_FILE}")
    try:
        data = json.loads(shown.stdout) if shown.returncode == 0 else {}
    except ValueError:
        return False
    land = data.get("land") if isinstance(data, dict) else None
    return bool(isinstance(land, dict) and land.get(approvals.SETTING))


def _check_approved(g: _Git, remote: str, target: str) -> int | None:
    """When the team asks for approval, stop until a person approved each shared interface change.

    The setting is read from the remote as well, so a branch can't turn it off for its own landing:
    turning it off is itself a change a person approves."""
    upstream = f"{remote}/{target}"
    on_remote, here = _team_setting(g, upstream), _team_setting(g, None)
    if not (on_remote or here):
        return None
    found = approvals.changes(g.root, upstream, "HEAD")
    if on_remote and not here:
        cid = approvals.change_id(f"{REPO_CONFIG_DIR}/{TEAM_FILE}", approvals.SETTING, "true", "false")
        turned_off = approvals.InterfaceChange(
            cid, f"{REPO_CONFIG_DIR}/{TEAM_FILE}", approvals.SETTING, "setting", "approve_interfaces: true",
            "approve_interfaces: false", [], cid in approvals.load(g.root),
        )  # fmt: skip
        found.append(turned_off)
    waiting = approvals.pending(found)
    if not waiting:
        return None
    out(style.red("✗ This changes interfaces other files use, and your team wants a person to approve that:"))
    for c in waiting[:10]:
        out(f"    [{c.id}] {approvals.describe(c)}")
    if len(waiting) > 10:
        out(f"    and {len(waiting) - 10} more")
    out(
        "  Nothing was pushed. Tell your user what changed and why; they approve it in VS Code's Ensemble panel "
        f"or by running `{me()} approve` in their own terminal (agents can't approve). Then `{me()} land` again."
    )
    return NEEDS_APPROVAL


def _defined_on(g: _Git, ref: str, symbol: str) -> bool:
    # POSIX classes: git grep -E has no \s or \b everywhere (Apple's git 2.39 matched nothing)
    pattern = rf"(def|class|function|func|fn)[[:space:]]+{re.escape(symbol)}([^[:alnum:]_]|$)"
    found = g.run("grep", "-q", "-E", pattern, ref)
    return found.returncode == 0


def _test(root: str, command: str, timeout: float) -> int | None:
    out(f"Running the tests: {style.cyan(command)}")
    try:
        # the team's own command (committed, or typed here): the same trust as the tests it runs
        ran = subprocess.run(  # noqa: S602
            command,
            shell=True,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        out(style.red(f"✗ The tests took longer than {int(timeout)} s"))
        return TESTS_FAILED
    if ran.returncode == 0:
        return None
    tail = (ran.stdout + ran.stderr).strip().splitlines()[-TAIL_LINES:]
    out(style.red("✗ The tests fail on top of the latest work, so nothing was pushed:"))
    for line in tail:
        out(f"    {line}")
    out(f"  Fix them (your branch is already rebased), commit, and `{me()} land` again.")
    out(
        "  If they fail on origin/main too, the failure isn't yours: tell the team (send_message), and land with"
        " `--no-test` only once they agree."
    )
    return TESTS_FAILED


def _push(g: _Git, remote: str, branch: str, target: str) -> bool:
    if branch == target:
        pushed = g.run("push", remote, f"HEAD:{target}", timeout=300)
    else:
        pushed = g.run("push", "--force-with-lease", remote, f"HEAD:{branch}", timeout=300)
    if pushed.returncode == 0:
        return True
    text = pushed.stderr + pushed.stdout
    if "rejected" in text or "fetch first" in text or "non-fast-forward" in text or "stale info" in text:
        return False
    raise CliError(f"git push failed: {text.strip().splitlines()[-1:] or pushed.returncode}")
