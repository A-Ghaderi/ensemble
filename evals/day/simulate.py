"""A simulated working day: three people's agents on one repository for eight hours.

The benchmark's agents work about a minute each; real sessions last hours, with many edits to the same
files. This drives Ensemble's server (the service layer, on a fake clock, no model) through a day of
scripted work and counts what each agent would be shown: warnings before an edit and notifications
after one, per person-hour, and how many of them were repeats or stale.

    python evals/day/simulate.py [--days 5] [--seed 1] [--overlap 0.0 0.2 0.5]

The repository: 6 packages of 6 modules with 6 functions each, a test file per package, and every
module importing its package's first module. Each person works through tasks back to back from 9:00
to 17:00 with a lunch hour: a task is one package, 1-3 modules, 1-3 functions in each and usually the
package's tests, for 30-120 minutes, with an edit every 2-6 minutes, each checked first. Each task is a
new agent session in the person's one checkout. *overlap* is how often a new task goes to a package a
teammate is working in right now.

What is counted, for each agent:
- shown warnings: checks that answered "warn" (the agent sees the text before its edit), and refusals
- notifications of medium or high severity delivered after an edit (messages excluded)
- a **repeat**: shown to the same session about the same file and teammates as before
- **stale**: the newest teammate activity it is about is over an hour old
- **same code**: a teammate edited one of the same functions in the last hour (what a warning is for);
  *first in a session*: the first time that session is shown it, which quieting repeats must not lose
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ensemble.server.semantic import lexical_judge
from ensemble.server.services import Ensemble
from ensemble.server.storage.database import Database

PEOPLE = ("alice", "bob", "carol")
PACKAGES = [f"pkg{p}" for p in range(6)]
MODULES = 6
FUNCTIONS = 6
DAY_START = 9 * 3600
LUNCH = (12 * 3600, 13 * 3600)
DAY_END = 17 * 3600
STALE_AFTER = 3600
ALARM = ("medium", "high", "block")
NOT_ALARMS = ("message", "handoff")


def module(pkg: str, m: int) -> str:
    return f"src/{pkg}/mod{m}.py"


def test_file(pkg: str) -> str:
    return f"tests/test_{pkg}.py"


@dataclass
class Task:
    pkg: str
    files: dict[str, list[str]]  # path -> functions it changes
    end: float


@dataclass
class Person:
    name: str
    member: Any
    rng: random.Random
    session: str | None = None
    task: Task | None = None
    tasks: int = 0
    next_edit: float = 0.0
    seen: set[tuple[str, str, tuple[str, ...]]] = field(default_factory=set)
    stats: dict[str, int] = field(default_factory=dict)

    def count(self, key: str, n: int = 1) -> None:
        self.stats[key] = self.stats.get(key, 0) + n


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def new_task(p: Person, people: list[Person], now: float, overlap: float) -> Task:
    busy = {q.task.pkg for q in people if q is not p and q.task is not None}
    if busy and p.rng.random() < overlap:
        pkg = p.rng.choice(sorted(busy))
    else:
        free = [k for k in PACKAGES if k not in busy] or PACKAGES
        pkg = p.rng.choice(free)
    files: dict[str, list[str]] = {}
    for m in p.rng.sample(range(MODULES), p.rng.randint(1, 3)):
        files[module(pkg, m)] = [f"f{m}_{i}" for i in p.rng.sample(range(FUNCTIONS), p.rng.randint(1, 3))]
    if p.rng.random() < 0.7:
        files[test_file(pkg)] = [f"test_{pkg}_{p.name}_{p.tasks}"]  # a new test of one's own
    return Task(pkg, files, now + p.rng.randint(30, 120) * 60)


@dataclass
class Edit:
    who: str
    path: str
    symbols: tuple[str, ...]
    at: float


def simulate(seed: int, overlap: float) -> dict[str, Any]:
    clock = Clock(1_800_000_000.0 + DAY_START)
    base = clock.t - DAY_START
    db = Database(":memory:")
    svc = Ensemble(db, judge=lexical_judge, clock=clock)
    out = svc.projects.create("day", "guarded", admin_name=PEOPLE[0])
    pid = out["project"]["id"]
    members = {PEOPLE[0]: out["admin_member"]}
    for name in PEOPLE[1:]:
        members[name] = svc.projects.join(pid, out["join_code"], name)["member"]
    people = [Person(n, members[n], random.Random(f"{seed}-{n}")) for n in PEOPLE]
    history: list[Edit] = []
    last_activity: dict[tuple[str, str], float] = {}

    def start(p: Person) -> None:
        p.task = new_task(p, people, clock.t, overlap)
        p.tasks += 1
        focus = f"Change {', '.join(sorted({s for fs in p.task.files.values() for s in fs})[:3])} in {p.task.pkg}"
        p.session = svc.sessions.upsert(
            p.member, external_id=f"{p.name}-{p.tasks}", agent="claude-code", cwd=f"/work/{p.name}/repo", focus=focus
        )["id"]
        p.seen = set()
        p.next_edit = clock.t + p.rng.randint(1, 4) * 60

    def stop(p: Person) -> None:
        if p.session:
            svc.sessions.end(p.member, p.session)
        p.session, p.task = None, None

    def teammates_of(conflicts: list[dict[str, Any]]) -> tuple[str, ...]:
        return tuple(sorted({c["member"] for c in conflicts if c.get("member")}))

    def label(p: Person, path: str, symbols: tuple[str, ...], about: tuple[str, ...], key: str) -> None:
        """Repeat / stale / same code, for something shown to *p* about *path* and teammates *about*."""
        repeat = (key, path, about) in p.seen
        if repeat:
            p.count("repeat")
        p.seen.add((key, path, about))
        newest = max((last_activity.get((t, path), 0.0) for t in about), default=0.0)
        if not newest or clock.t - newest > STALE_AFTER:
            p.count("stale")
        same = any(
            e.who in about and e.path == path and set(e.symbols) & set(symbols) and clock.t - e.at <= STALE_AFTER
            for e in history
        )
        if same:
            p.count("same_code")
            if not repeat:
                p.count("same_code_first")
                p.count("same_code_first_warning" if key == "warn" else "same_code_first_notification")

    def edit(p: Person) -> None:
        assert p.task is not None and p.session is not None
        path = p.rng.choice(sorted(p.task.files))
        symbols = tuple(p.rng.sample(p.task.files[path], min(len(p.task.files[path]), p.rng.randint(1, 2))))
        p.count("edits")
        result = svc.activity.check(p.member, path, list(symbols), p.session)
        if result["decision"] in ("warn", "deny"):
            about = teammates_of(result["conflicts"])
            alarm = any(c["severity"] in ALARM for c in result["conflicts"])
            p.count("shown_warnings")
            if alarm:
                p.count("alarms")
                p.count("alarm_warnings")
            if not alarm:
                p.count("shown_low")
            before = p.stats.get("repeat", 0)
            label(p, path, symbols, about, "warn")
            if p.stats.get("repeat", 0) > before:
                p.count("repeat_warning_alarm" if alarm else "repeat_warning_low")
            if result["decision"] == "deny":
                p.count("refused")
                return
        pkg = path.split("/")[1] if path.startswith("src/") else path.removeprefix("tests/test_").removesuffix(".py")
        imports = [module(pkg, 0)] if path != module(pkg, 0) and path.startswith("src/") else []
        svc.activity.record_edit(
            p.member, p.session, path, list(symbols), tool="Edit", lines_added=p.rng.randint(1, 20),
            lines_removed=p.rng.randint(0, 10), imports=imports,
        )  # fmt: skip
        history.append(Edit(p.name, path, symbols, clock.t))
        last_activity[(p.name, path)] = clock.t
        for n in svc.notifications.pending(p.member, p.session, mark_delivered=True, limit=500):
            if n["kind"] in NOT_ALARMS:
                continue
            p.count("notifications")
            if n["severity"] in ALARM:
                p.count("alarms")
                p.count("alarm_notifications")
                ref = n.get("ref") or {}
                about = tuple(sorted({str(x) for x in (ref.get("by"), ref.get("about")) if x}))
                npath = str(ref.get("path") or "")
                label(p, npath, symbols, about, f"note:{n['kind']}")

    step = 30
    end = clock.t - DAY_START + DAY_END
    while clock.t < end:
        local = clock.t - base
        at_lunch = LUNCH[0] <= local < LUNCH[1]
        for p in people:
            if at_lunch:
                if p.task is not None:
                    stop(p)
                continue
            if p.task is None or clock.t >= p.task.end:
                stop(p)
                start(p)
            if clock.t >= p.next_edit:
                edit(p)
                p.next_edit = clock.t + p.rng.randint(2, 6) * 60
            if p.session and int(local) % 300 == 0:
                svc.sessions.heartbeat(p.member, p.session)
        clock.t += step
    for p in people:
        stop(p)
    hours = (DAY_END - DAY_START - (LUNCH[1] - LUNCH[0])) / 3600
    db.close()
    return {"hours": hours, "people": {p.name: dict(p.stats, tasks=p.tasks) for p in people}}


KEYS = (
    "edits", "shown_warnings", "alarms", "alarm_warnings", "alarm_notifications", "repeat", "stale", "same_code",
    "same_code_first", "refused",
)  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=5, help="simulated days per overlap level (seeds 1..N)")
    ap.add_argument("--seed", type=int, default=1, help="first seed")
    ap.add_argument("--overlap", type=float, nargs="+", default=[0.0, 0.2, 0.5])
    ap.add_argument("--totals", action="store_true", help="counts over all days and people, not rates")
    a = ap.parse_args()
    if a.totals:
        for overlap in a.overlap:
            tot: dict[str, int] = {}
            for seed in range(a.seed, a.seed + a.days):
                for stats in simulate(seed, overlap)["people"].values():
                    for k, v in stats.items():
                        tot[k] = tot.get(k, 0) + v
            print(f"{overlap:.0%}: " + ", ".join(f"{k} {tot.get(k, 0)}" for k in (*KEYS, "same_code_first_warning", "same_code_first_notification", "tasks")))
        return
    print("Per person-hour, mean over people and days (± sd over days). 3 people, 7 working hours a day.\n")
    print(
        "| Overlap | Edits | Shown warnings | Alarms | from warnings | from notifications | Repeats | Stale "
        "| Same code | first in a session | Refused |"
    )
    print("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for overlap in a.overlap:
        per_day: dict[str, list[float]] = {k: [] for k in KEYS}
        for seed in range(a.seed, a.seed + a.days):
            r = simulate(seed, overlap)
            person_hours = r["hours"] * len(r["people"])
            for k in KEYS:
                per_day[k].append(sum(s.get(k, 0) for s in r["people"].values()) / person_hours)
        cells = []
        for k in KEYS:
            vals = per_day[k]
            sd = statistics.stdev(vals) if len(vals) > 1 else 0.0
            cells.append(f"{statistics.mean(vals):.1f} ± {sd:.1f}")
        print(f"| {overlap:.0%} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
