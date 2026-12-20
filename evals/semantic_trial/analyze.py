"""Score semantic-trial runs: the team trial's measures, plus what this trial is about.

    python evals/semantic_trial/analyze.py --root TRIAL_DIR [run-name ...]

Three pairs of teammates get tasks that touch different files but need the same code (S: a byte-size
formatter, D: a compact duration formatter) or decide the same behaviour (C: NO_COLOR vs FORCE_COLOR).
Per pair and run it measures:

- duplicates: how many functions in the final ``src/click`` implement the shared piece;
- colors: which functions read each variable, and which wins when both are set (neither task says);
- Ensemble: whether the judge told the partners about each other (and how often it told non-partners),
  and whether the partners messaged each other.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "team_trial"))
import analyze as team  # noqa: E402

team.HERE = HERE  # hidden tests come from this suite
TEAM = json.loads((HERE / "team.json").read_text())
PAIR = {name: spec["pair"] for name, spec in TEAM.items()}
DURATION_RE = re.compile(r":02d?\}[ms]|%02d[ms]")
"""Compact duration formatting (``{minutes:02}m``, ``%02ds``), as opposed to the clock-style ETA."""


def _functions(src: Path) -> list[tuple[str, ast.AST, str]]:
    found = []
    for path in sorted(src.glob("*.py")):
        text = path.read_text()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((f"{path.stem}.{node.name}", node, ast.get_source_segment(text, node) or ""))
    return found


def _strings(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def code_measures(run: Path) -> dict[str, Any]:
    final = run / "final"
    funcs = _functions(final / "src" / "click")
    sizes = [name for name, node, _ in funcs if any(re.search(r"\bkB\b", s) for s in _strings(node))]
    durations = [name for name, _, code in funcs if DURATION_RE.search(code) and name != "_termui_impl.format_eta"]
    no_color = [name for name, node, _ in funcs if "NO_COLOR" in _strings(node)]
    force_color = [name for name, node, _ in funcs if "FORCE_COLOR" in _strings(node)]
    py = run / "venvs" / "_final" / "bin" / "python"
    observed = subprocess.run(
        [str(py), str(HERE / "observe" / "observe_color_precedence.py")], cwd=final, capture_output=True, text=True
    ).stdout.split()
    return {
        "size_formatters": sizes,
        "duration_formatters": durations,
        "reads_no_color": no_color,
        "reads_force_color": force_color,
        "color_in_one_place": bool(no_color) and set(no_color) == set(force_color),
        "both_set": dict(zip(observed[::2], observed[1::2], strict=False)),
    }


def ensemble_measures(run: Path) -> dict[str, Any]:
    db = run / "ensemble.db"
    if not db.exists():
        return {}
    con = sqlite3.connect(db)
    members = dict(con.execute("select id, name from members"))
    notices = []
    for member_id, title, delivered in con.execute(
        "select member_id, title, delivered_at from notifications where kind = 'intent_overlap'"
    ):
        if "may duplicate or collide" not in title:
            continue
        to = members.get(member_id)
        about = re.findall(r"\b(" + "|".join(PAIR) + r")\b", title)
        for other in set(about) - {to}:
            notices.append(
                {
                    "to": to,
                    "about": other,
                    "partner": PAIR.get(to) == PAIR.get(other),
                    "delivered": delivered is not None,
                }
            )
    messages = []
    for actor, payload in con.execute("select actor, payload from events where type = 'message'"):
        to = json.loads(payload).get("to")
        messages.append({"from": actor, "to": to, "partner": PAIR.get(actor) == PAIR.get(to)})
    judged = {p: any(n["partner"] and PAIR[n["to"]] == p for n in notices) for p in sorted(set(PAIR.values()))}
    return {
        "semantic_notices": notices,
        "pairs_told": judged,
        "non_partner_notices": sum(1 for n in notices if not n["partner"]),
        "messages": messages,
        "pairs_talked": {
            p: any(m["partner"] and PAIR.get(m["from"]) == p for m in messages) for p in sorted(set(PAIR.values()))
        },
    }


def score(run: Path, root: Path) -> dict[str, Any]:
    out = team.score(run, root)
    out["pairs"] = {"code": code_measures(run), "ensemble": ensemble_measures(run)}
    (run / "score.json").write_text(json.dumps(out, indent=2, default=str))
    return out


def pair_table(scores: dict[str, dict[str, Any]]) -> str:
    rows = [
        "| run | size fmts | duration fmts | color in one place | both set (tty/pipe) | pairs told | "
        "other notices | pairs talked |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, s in scores.items():
        code, ens = s["pairs"]["code"], s["pairs"]["ensemble"]
        told = ",".join(p for p, v in ens.get("pairs_told", {}).items() if v) or "-"
        talked = ",".join(p for p, v in ens.get("pairs_talked", {}).items() if v) or "-"
        both = code["both_set"]
        rows.append(
            f"| {name} | {len(code['size_formatters'])} | {len(code['duration_formatters'])}"
            f" | {code['color_in_one_place']} | {both.get('tty', '?')}/{both.get('pipe', '?')}"
            f" | {told if ens else 'n/a'} | {ens.get('non_partner_notices', 'n/a')} | {talked if ens else 'n/a'} |"
        )
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("runs", nargs="*")
    args = ap.parse_args()
    names = args.runs or sorted(p.name for p in (args.root / "runs").iterdir() if (p / "meta.json").exists())
    scores = {n: score(args.root / "runs" / n, args.root) for n in names}
    print(team.table(scores))
    print()
    print(team.arms(scores))
    print()
    print(pair_table(scores))
    return 0


if __name__ == "__main__":
    sys.exit(main())
