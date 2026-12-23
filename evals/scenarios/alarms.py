"""Label every alarm Ensemble gave in benchmark runs: was it true, and did it matter?

An *alarm* is what ``bench.py`` counts: a warning before an edit, or a notification, of medium or high
severity (``--low`` adds the low ones). Messages from teammates and handoffs are not alarms. Each one
names a teammate and files; it gets one label:

- ``self``: it names the person it was given to (a bug).
- ``inaccurate``: the teammate it names never touched the files it names in this run (their edits, their
  commits, or, for the first teammate in in-flight mode, the change they started with).
- ``repeat``: the same teammate, kind and files as an earlier alarm to the same person in the run.
- ``relevant``: true, and about the collision the scenario was built around: in a colliding scenario,
  an alarm whose files are all files the scenario's teammates were meant to change (its reference
  solution and in-flight change, deletions included), or, for an interface change, whose changed
  module is one of them (any file importing it is affected); in any scenario, an alarm about a file git
  then reported conflicting for that person (from their transcript); in a control otherwise, only if
  git reported a conflict in that run (two people adding at the same spot of one file do conflict).
- ``irrelevant``: true, but about nothing that collides: a false alarm.

Precision is relevant / all. The labels are rules, so ``sample`` prints alarms at random with their full
text, to check the rules by hand.

    python evals/scenarios/alarms.py label --root RUNS [--root MORE] [--out labels.jsonl]
    python evals/scenarios/alarms.py sample --labels labels.jsonl -n 40 --seed 1
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SCENARIOS = HERE / "scenarios"
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
INFORM = ("message", "handoff")
"""Notification kinds that inform rather than warn: not alarms (as in ``bench.alarms``)."""


def files_under(root: Path) -> set[str]:
    """Files an overlay changes: its files, and those its ``.delete`` list removes."""
    if not root.is_dir():
        return set()
    out = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.name != ".delete"}
    deleted = root / ".delete"
    return out | (set(deleted.read_text().split()) if deleted.exists() else set())


def transcript_edits(path: Path, checkout: str) -> set[str]:
    """Repository paths the agent of transcript *path* changed with an edit tool."""
    out: set[str] = set()
    if not path.exists():
        return out
    for line in path.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") != "assistant":
            continue
        for block in ev.get("message", {}).get("content", []):
            if isinstance(block, dict) and block.get("name") in EDIT_TOOLS:
                target = str((block.get("input") or {}).get("file_path") or "")
                marker = f"/{checkout}/"
                if marker in target:
                    out.add(target.split(marker, 1)[1])
    return out


_GIT_CONFLICT = re.compile(r"Merge conflict in ([^\s\\\"]+)")
_LAND_CONFLICTS = re.compile(r"conflicts in:((?:\\n {2,}[^\s\\\"]+)+)")


def conflicted_files(path: Path) -> set[str]:
    """Files git reported conflicting for the agent of transcript *path* (rebase, merge or ``land``)."""
    if not path.exists():
        return set()
    text = path.read_text(errors="replace")
    found = set(_GIT_CONFLICT.findall(text))
    for block in _LAND_CONFLICTS.findall(text):
        found |= {line.strip() for line in block.split("\\n") if "/" in line or "." in line}
    return found


def commit_files(origin: Path, base: str) -> dict[str, set[str]]:
    """Files each author's commits on origin's main changed since *base*."""
    out: dict[str, set[str]] = defaultdict(set)
    if not origin.is_dir():
        return out
    log = subprocess.run(
        ["git", "-C", str(origin), "log", "--no-renames", "--format=@%an", "--name-only", f"{base}..main"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    author = ""
    for line in log.splitlines():
        if line.startswith("@"):
            author = line[1:]
        elif line.strip() and author:
            out[author].add(line.strip())
    return out


def teammate_of(kind: str, about: str, title: str, ref: dict[str, Any]) -> list[str]:
    if isinstance(ref.get("by"), str):
        return [ref["by"]]
    if about:
        return [n.strip() for n in about.split(",") if n.strip()]
    if kind == "intent_overlap":  # "Your «X» may duplicate … work by alice, bob" / "bob started «X» …"
        by = re.search(r"work by ([\w, ]+?)(?: —|$)", title)
        if by:
            return [n.strip() for n in by.group(1).split(",") if n.strip()]
        if title.startswith("Your other agent session"):
            return []
    found = re.findall(r"\bwith (\w+)", title) or re.findall(r"^(\w+) ", title)
    return found[:1]


def alarm_files(kind: str, path: str, ref: dict[str, Any]) -> tuple[set[str], set[str]]:
    """(the teammate's files, the person's files) an alarm is about."""
    if "dependent" in ref:  # the teammate changes `path`'s interface; my `dependent` imports it
        return {path}, {str(ref["dependent"])}
    if "imports" in ref:  # the teammate writes `path`, which imports my `imports`
        return {path}, {str(ref["imports"])}
    return {path}, {path}


def run_alarms(run: Path, low: bool) -> list[dict[str, Any]]:
    score = json.loads((run / "score.json").read_text())
    meta = json.loads((run / "meta.json").read_text())
    sc_dir = SCENARIOS / score["scenario"]
    spec = json.loads((sc_dir / "scenario.json").read_text())
    team = list(spec["team"])
    designed = files_under(sc_dir / "reference") | files_under(sc_dir / "inflight")
    touched: dict[str, set[str]] = {n: transcript_edits(run / "transcripts" / f"{n}.jsonl", n) for n in team}
    for author, files in commit_files(run / "origin.git", meta.get("base", "")).items():
        touched.setdefault(author, set()).update(files)
    if meta.get("mode") == "inflight" and team:
        touched[team[0]].update(files_under(sc_dir / "inflight"))
    conflicts = sum(int(t.get("conflicts", 0)) for t in score.get("teammates", {}).values())
    conflicted = {n: conflicted_files(run / "transcripts" / f"{n}.jsonl") for n in team}
    severities = ("low", "medium", "high", "block") if low else ("medium", "high", "block")
    out: list[dict[str, Any]] = []
    for person in team:
        db = run / "machines" / person / "data" / "ensemble" / "server.db"
        if not db.exists():
            continue
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            member = con.execute("SELECT id FROM members WHERE name = ?", (person,)).fetchone()
            if member is None:
                continue
            rows = con.execute(
                "SELECT 'warning', kind, severity, path, about, '', '{}', created_at FROM warnings WHERE member_id = ? "
                "UNION ALL SELECT 'notification', kind, severity, COALESCE(json_extract(ref, '$.path'), ''), '', "
                "title || ' — ' || body, ref, created_at FROM notifications WHERE member_id = ? AND kind NOT IN "
                f"({','.join('?' * len(INFORM))}) ORDER BY 8",
                (member[0], member[0], *INFORM),
            ).fetchall()
        finally:
            con.close()
        seen: set[tuple[str, ...]] = set()
        for source, kind, severity, path, about, text, ref_json, at in rows:
            if severity not in severities:
                continue
            ref = json.loads(ref_json or "{}")
            mates = teammate_of(kind, about, text, ref)
            theirs, mine = alarm_files(kind, path, ref)
            # an interface change the scenario is built on matters to any file that imports it, even a test
            # the agent wrote itself: told to the importer (`dependent`) or to the one changing it (`imports`)
            changed = theirs if "dependent" in ref else mine if "imports" in ref else None
            key = (kind, ",".join(sorted(m for m in mates if m != person)), ",".join(sorted(theirs | mine)))
            others = [m for m in mates if m != person]  # a warning naming the person and a teammate: the teammate
            if not others:
                label = "self"
            elif kind == "intent_overlap":  # work, not files: true if the scenario's teammates' work collides
                label = "repeat" if key in seen else "relevant" if spec.get("collides") else "irrelevant"
            elif not any(theirs & touched.get(m, set()) for m in others):
                label = "inaccurate"
            elif key in seen:
                label = "repeat"
            elif (theirs | mine) & conflicted.get(person, set()):
                label = "relevant"  # git did conflict there for this person
            elif spec.get("collides") and (changed if changed is not None else theirs | mine) <= designed:
                label = "relevant"
            elif not spec.get("collides") and conflicts:
                label = "relevant"
            else:
                label = "irrelevant"
            seen.add(key)
            out.append(
                {
                    "run": f"{score['scenario']}/{run.name}",
                    "scenario": score["scenario"],
                    "collides": bool(spec.get("collides")),
                    "to": person,
                    "teammates": mates,
                    "source": source,
                    "kind": kind,
                    "severity": severity,
                    "files": sorted(theirs | mine),
                    "text": text or f"{kind} warning about {path} ({about})",
                    "label": label,
                }
            )
    return out


def runs_under(root: Path, arm: str, max_run: int = 0) -> list[Path]:
    runs = sorted(p for p in root.glob(f"runs/*/{arm}-*") if (p / "score.json").exists())
    return [p for p in runs if not max_run or int(p.name.rsplit("-", 1)[1]) <= max_run]


def agent_minutes(run: Path) -> float:
    score = json.loads((run / "score.json").read_text())
    return sum(float(t.get("minutes", 0)) for t in score.get("teammates", {}).values())


def report(alarms: list[dict[str, Any]], runs: list[Path]) -> str:
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    for a in alarms:
        by_kind["colliding" if a["collides"] else "control"][a["label"]] += 1
    n_runs = Counter("colliding" if json.loads((r / "score.json").read_text()).get("collides") else "control" for r in runs)
    labels = ["relevant", "repeat", "irrelevant", "inaccurate", "self"]
    lines = [
        "| Kind | Runs | Alarms | " + " | ".join(labels) + " | Precision | False alarms per run |",
        "|---|---:|---:|" + "---:|" * len(labels) + "---:|---:|",
    ]
    for kind in ("colliding", "control"):
        c = by_kind[kind]
        total = sum(c.values())
        false = c["irrelevant"] + c["inaccurate"] + c["self"]
        prec = f"{c['relevant'] / total:.0%}" if total else "–"
        per_run = f"{false / n_runs[kind]:.2f}" if n_runs[kind] else "–"
        lines.append(
            f"| {kind} | {n_runs[kind]} | {total} | " + " | ".join(str(c[x]) for x in labels) + f" | {prec} | {per_run} |"
        )
    minutes = sum(agent_minutes(r) for r in runs)
    false_all = sum(1 for a in alarms if a["label"] in ("irrelevant", "inaccurate", "self"))
    lines += [
        "",
        f"Agent time: {minutes:.0f} minutes over {len(runs)} runs; false alarms per agent-hour: "
        f"{false_all / (minutes / 60):.1f}" if minutes else "",
    ]
    per_scenario: dict[str, Counter[str]] = defaultdict(Counter)
    for a in alarms:
        per_scenario[a["scenario"]][a["label"]] += 1
    lines += ["", "| Scenario | " + " | ".join(labels) + " |", "|---|" + "---:|" * len(labels)]
    for sc in sorted(per_scenario):
        lines.append(f"| {sc} | " + " | ".join(str(per_scenario[sc][x]) for x in labels) + " |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    lab = sub.add_parser("label")
    lab.add_argument("--root", type=Path, action="append", required=True)
    lab.add_argument("--arm", default="ensemble")
    lab.add_argument("--low", action="store_true", help="count low-severity alarms too")
    lab.add_argument("--max-run", type=int, default=0, help="only runs 1..N of each scenario (to compare sweeps)")
    lab.add_argument("--out", type=Path)
    smp = sub.add_parser("sample")
    smp.add_argument("--labels", type=Path, required=True)
    smp.add_argument("-n", type=int, default=40)
    smp.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    if args.cmd == "label":
        runs = [r for root in args.root for r in runs_under(root, args.arm, args.max_run)]
        alarms = [a for r in runs for a in run_alarms(r, args.low)]
        if args.out:
            args.out.write_text("".join(json.dumps(a) + "\n" for a in alarms))
        print(report(alarms, runs))
    else:
        alarms = [json.loads(line) for line in args.labels.read_text().splitlines()]
        for i, a in enumerate(random.Random(args.seed).sample(alarms, min(args.n, len(alarms))), 1):
            print(f"[{i}] {a['label'].upper()} · {a['run']} · to {a['to']} about {','.join(a['teammates'])} · {a['kind']}")
            print(f"    files: {', '.join(a['files'])}")
            print(f"    {a['text'][:400]}")


if __name__ == "__main__":
    main()
