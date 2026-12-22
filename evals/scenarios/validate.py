"""Check every scenario before agents run it: each hidden check fails on the starting code (so it tests
something) and passes on the scenario's reference solution, whose project tests pass too.

    python evals/scenarios/validate.py [SCENARIO ...]
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench import Scenario, all_scenarios, overlay


def run(cmd: str, cwd: Path) -> bool:
    path = f"{Path(sys.executable).parent}:{os.environ['PATH']}"  # `python` is this interpreter, with pytest
    env = {**os.environ, "PATH": path, "PYTHONDONTWRITEBYTECODE": "1"}
    res = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True, check=False)  # noqa: S602 (fixed commands from the scenario files)
    return res.returncode == 0


def checks(sc: Scenario, repo: Path) -> dict[str, bool]:
    out = {}
    for label, file in sc.checks.items():
        dest = sc.place_hidden(repo, label, file)
        out[label] = run(sc.hidden_cmd.format(file=dest.relative_to(repo)), repo)
        dest.unlink()
    return out


def validate(sc: Scenario) -> list[str]:
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "base"
        shutil.copytree(sc.project_dir, base, ignore=shutil.ignore_patterns("bench.json", "__pycache__"))
        sc.seed(base)
        if not run(sc.suite, base):
            problems.append("the project's tests fail on the starting code")
        for label, ok in checks(sc, base).items():
            if ok:
                problems.append(f"check {label} passes on the starting code")
        ref = Path(tmp) / "ref"
        shutil.copytree(base, ref)
        overlay(sc.dir / "reference", ref)
        if sc.inflight:
            first = next(iter(sc.checks))
            flight = Path(tmp) / "inflight"
            shutil.copytree(base, flight)
            overlay(sc.dir / "inflight", flight)
            if not run(sc.suite, flight):
                problems.append("the project's tests fail on the in-flight change")
            if not checks(sc, flight)[first]:
                problems.append(f"check {first} fails on the in-flight change")
        if not run(sc.suite, ref):
            problems.append("the project's tests fail on the reference solution")
        for label, ok in checks(sc, ref).items():
            if not ok:
                problems.append(f"check {label} fails on the reference solution")
    return problems


def main(argv: list[str]) -> int:
    scenarios = [Scenario(name) for name in argv] if argv else all_scenarios()
    bad = 0
    for sc in scenarios:
        problems = validate(sc)
        bad += bool(problems)
        print(f"{'✗' if problems else '✓'} {sc.id}" + "".join(f"\n    {p}" for p in problems))
    print(f"{len(scenarios) - bad}/{len(scenarios)} scenarios valid")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
