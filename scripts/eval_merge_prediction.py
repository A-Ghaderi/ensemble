"""Evaluate merge-conflict prediction against what git actually does.

Each scenario builds a real repository: a shared base, optionally an upstream commit that only one
teammate has (so their merge-bases differ), then two teammates' random edits on their own branches
(line changes, insertions, deletions, appended functions, new files, deleted files, binary changes).
Prediction runs the production pipeline: :func:`ensemble.daemon.gitstate.working_set` on each
checkout → :func:`ensemble.server.services.workspaces.clean_files` → :func:`ensemble.server.merges.predict`.

Ground truth is ``git merge-tree --write-tree``: after A merges, which files conflict when B merges?
Files that would conflict with the upstream commit alone can't be attributed to the teammate, so they
are left out of the score (and counted).

Scored per file changed by both teammates (other files can't conflict between them):

    python scripts/eval_merge_prediction.py --scenarios 300 --seed 7 [--no-fetch] [--show-misses]
"""

from __future__ import annotations

import argparse
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ensemble.daemon.gitstate import Git, working_set
from ensemble.server.merges import predict
from ensemble.server.services.workspaces import clean_files

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "eval",
    "GIT_AUTHOR_EMAIL": "eval@example.com",
    "GIT_COMMITTER_NAME": "eval",
    "GIT_COMMITTER_EMAIL": "eval@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}
MODULES = 3
FUNCTIONS = 8
BODY = 4
NEW_FILES = ("pkg/new_a.py", "pkg/new_b.py")


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=check)


def function(module: int, index: int) -> list[str]:
    return [
        f"def f{module}_{index}(x):",
        f"    a = x + {index}",
        f"    b = a * {module + 2}",
        f"    c = b - {index + module}",
        "    return c",
    ]


def base_files() -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    for m in range(MODULES):
        lines: list[str] = []
        for i in range(FUNCTIONS):
            if lines:
                lines += ["", ""]
            lines += function(m, i)
        files[f"pkg/mod{m}.py"] = lines
    files["README.md"] = [f"Line {i} of the readme." for i in range(1, 13)]
    return files


@dataclass
class Tree:
    text: dict[str, list[str]]
    binary: dict[str, bytes] = field(default_factory=lambda: {"assets/logo.bin": b"\x00\x01base"})

    def copy(self) -> Tree:
        return Tree({p: list(lines) for p, lines in self.text.items()}, dict(self.binary))

    def write(self, root: Path) -> None:
        for path in list(root.glob("**/*")):
            if path.is_file() and ".git" not in path.parts:
                path.unlink()
        for path, lines in self.text.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(lines) + "\n")
        for path, data in self.binary.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def body_lines(lines: list[str]) -> list[int]:
    """Indexes of function body lines (safe to change without breaking structure)."""
    return [i for i, line in enumerate(lines) if line.startswith("    ")]


def mutate(tree: Tree, rng: random.Random, tag: str, ops: int) -> list[str]:
    """Apply *ops* random edits; returns a description of each."""
    done: list[str] = []
    modules = [p for p in tree.text if p.startswith("pkg/mod")]
    for _ in range(ops):
        op = rng.choices(
            ["modify", "insert", "delete", "append", "new_file", "delete_file", "binary", "readme"],
            weights=[30, 15, 8, 8, 6, 3, 3, 6],
        )[0]
        if op in ("modify", "insert", "delete", "append"):
            candidates = modules
        elif op == "delete_file":
            candidates = [p for p in modules if p in tree.text]
        else:
            candidates = modules
        candidates = [p for p in candidates if p in tree.text]
        if not candidates:
            continue
        path = rng.choice(candidates)
        lines = tree.text.get(path, [])
        body = body_lines(lines)
        if op == "modify" and body:
            i = rng.choice(body)
            lines[i] = lines[i] + f"  # {tag}{rng.randint(0, 999)}"
        elif op == "insert" and body:
            i = rng.choice(body)
            lines[i + 1 : i + 1] = [f"    log('{tag}{rng.randint(0, 999)}')"]
        elif op == "delete" and len(body) > 1:
            i = rng.choice(body)
            if lines[i].strip().startswith("return"):
                continue
            del lines[i]
        elif op == "append":
            lines += ["", "", f"def extra_{tag}{rng.randint(0, 999)}():", "    return 0"]
        elif op == "new_file":
            path = rng.choice(NEW_FILES)
            variant = rng.choice(["one", "two"])
            tree.text[path] = [f"def created_{variant}():", "    return 1"]
        elif op == "delete_file":
            del tree.text[path]
        elif op == "binary":
            path = "assets/logo.bin"
            tree.binary[path] = b"\x00\x01" + f"{tag}{rng.randint(0, 999)}".encode()
        elif op == "readme":
            path = "README.md"
            readme = tree.text[path]
            i = rng.randrange(len(readme))
            readme[i] = readme[i] + f" ({tag}{rng.randint(0, 99)})"
        else:
            continue
        done.append(f"{op}:{path}")
    return done


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message, "--allow-empty")
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def conflicts(repo: Path, ours: str, theirs: str) -> set[str]:
    result = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs, check=False)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr)
    return set(result.stdout.splitlines()[1:]) if result.returncode == 1 else set()


def record(name: str, ws: Any, fetched: bool = True) -> dict[str, Any]:
    files = clean_files(ws.files)
    if not fetched:  # as if this checkout never fetched the shared branch's newer commits
        for change in files.values():
            change.pop("tip_blob", None)
            change.pop("tip_ranges", None)
    return {"id": name, "member_id": name, "member_name": name, "branch": name, "files": files}


@dataclass
class Outcome:
    path: str
    predicted: str  # certain / likely / possible / none
    kind: str
    actual: bool
    different_bases: bool


def scenario(rng: random.Random, workdir: Path, fetched: bool = True) -> list[Outcome]:
    repo = workdir / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    base = Tree(base_files())
    base.write(repo)
    c1 = commit(repo, "base")
    upstream = rng.random() < 0.5
    main_tree = base.copy()
    if upstream:  # someone else merged into main after B branched
        mutate(main_tree, rng, "up", rng.randint(1, 3))
        main_tree.write(repo)
    c2 = commit(repo, "upstream") if upstream else c1

    a_tree = main_tree.copy()
    mutate(a_tree, rng, "A", rng.randint(1, 5))
    git(repo, "checkout", "-qb", "a", c2)
    a_tree.write(repo)
    a_commit = commit(repo, "A")

    b_tree = base.copy()
    mutate(b_tree, rng, "B", rng.randint(1, 5))
    git(repo, "checkout", "-qb", "b", c1)
    b_tree.write(repo)
    b_commit = commit(repo, "B")
    git(repo, "checkout", "-q", "main")

    # each teammate's checkout, as their daemon sees it
    worktrees = {}
    for name in ("a", "b"):
        path = workdir / f"wt-{name}"
        git(repo, "worktree", "add", "-q", str(path), name)
        worktrees[name] = working_set(Git(str(path)), "main")
    wa, wb = record("A", worktrees["a"]), record("B", worktrees["b"], fetched)

    ambiguous = conflicts(repo, c2, b_commit) if upstream else set()
    actual = conflicts(repo, a_commit, b_commit) - ambiguous
    risks = {r["path"]: r for r in predict(wb, [wa])}
    both = set(wa["files"]) & set(wb["files"])
    different_bases = upstream
    outcomes = []
    for path in sorted(ambiguous & both):
        outcomes.append(Outcome(path, "excluded", "-", False, True))
    for path in sorted((both | actual) - ambiguous):
        risk = risks.get(path)
        outcomes.append(
            Outcome(
                path=path,
                predicted=risk["confidence"] if risk else "none",
                kind=risk["kind"] if risk else "-",
                actual=path in actual,
                different_bases=different_bases
                and wa["files"].get(path, {}).get("base_blob") != wb["files"].get(path, {}).get("base_blob"),
            )
        )
    return outcomes


def ratio(a: int, b: int) -> str:
    return f"{a / b:6.1%}" if b else "   n/a"


def report(outcomes: list[Outcome], title: str) -> float:
    """Print the scores; returns the F1 of warning on high-severity predictions."""
    excluded = sum(1 for o in outcomes if o.predicted == "excluded")
    outcomes = [o for o in outcomes if o.predicted != "excluded"]
    note = f"; {excluded} more conflict with upstream alone, not scored" if excluded else ""
    print(f"\n{title}  ({len(outcomes)} files changed by both teammates{note})")
    by_class: Counter[tuple[str, bool]] = Counter((o.predicted, o.actual) for o in outcomes)
    print(f"  {'prediction':<10} {'files':>6} {'conflicted':>11} {'precision':>10}")
    for label in ("certain", "likely", "possible", "none"):
        total = by_class[(label, True)] + by_class[(label, False)]
        print(f"  {label:<10} {total:>6} {by_class[(label, True)]:>11} {ratio(by_class[(label, True)], total):>10}")
    actual = sum(1 for o in outcomes if o.actual)
    scores: list[float] = []
    for name, flagged in (
        ("warn on certain+likely (high severity)", ("certain", "likely")),
        ("warn on any prediction (incl. possible)", ("certain", "likely", "possible")),
    ):
        tp = sum(1 for o in outcomes if o.actual and o.predicted in flagged)
        fp = sum(1 for o in outcomes if not o.actual and o.predicted in flagged)
        fn = actual - tp
        precision, recall = (tp / (tp + fp) if tp + fp else 1.0), (tp / actual if actual else 1.0)
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        print(f"  {name}: precision {precision:.1%}, recall {recall:.1%}, F1 {f1:.3f}  (tp {tp}, fp {fp}, fn {fn})")
        scores.append(f1)
    return scores[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenarios", type=int, default=200)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--show-misses", action="store_true", help="print each wrong prediction")
    parser.add_argument(
        "--no-fetch", action="store_true", help="the teammate who is behind never fetched (no tip mapping)"
    )
    parser.add_argument("--require", type=float, metavar="F1", help="exit 1 if the overall high-severity F1 is lower")
    args = parser.parse_args()
    if shutil.which("git") is None:
        print("git is required")
        return 2
    rng = random.Random(args.seed)
    outcomes: list[Outcome] = []
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="ensemble-eval-") as tmp:
        for n in range(args.scenarios):
            workdir = Path(tmp) / f"s{n}"
            workdir.mkdir()
            found = scenario(rng, workdir, fetched=not args.no_fetch)
            outcomes += found
            if args.show_misses:
                for o in found:
                    wrong = o.predicted != "excluded" and (o.predicted in ("certain", "likely")) != o.actual
                    if wrong:
                        print(f"  scenario {n}: {o.path} predicted {o.predicted}/{o.kind}, git conflict: {o.actual}")
            shutil.rmtree(workdir)
    elapsed = time.monotonic() - started
    mode = ", behind teammate never fetched" if args.no_fetch else ""
    print(f"{args.scenarios} scenarios (seed {args.seed}{mode}) in {elapsed:.1f}s")
    overall = report(outcomes, "All files")
    report([o for o in outcomes if not o.different_bases], "Same base version of the file")
    report([o for o in outcomes if o.different_bases], "Different base versions (one teammate is behind)")
    kinds = Counter((o.kind, o.actual) for o in outcomes if o.kind != "-")
    print("\nBy kind (predicted → actually conflicted):")
    for kind in sorted({k for k, _ in kinds}):
        print(f"  {kind:<14} {kinds[(kind, True)]:>4} / {kinds[(kind, True)] + kinds[(kind, False)]}")
    if args.require is not None and overall < args.require:
        print(f"\nFAIL: F1 {overall:.3f} is below the required {args.require:.3f}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
