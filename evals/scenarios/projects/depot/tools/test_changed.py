"""Run the tests for the files changed since origin/main, committed or not.

``depot/<name>.py`` is tested by ``tests/test_<name>.py``; a changed test file runs itself.
"""

import subprocess
import sys
from pathlib import Path


def git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def changed() -> set[str]:
    base = git("merge-base", "HEAD", "origin/main")[0]
    return set(git("diff", "--name-only", base)) | set(git("ls-files", "--others", "--exclude-standard"))


def tests_for(paths: set[str]) -> list[str]:
    found = set()
    for path in paths:
        p = Path(path)
        if p.parts[:1] == ("tests",) and p.name.startswith("test_") and p.suffix == ".py":
            found.add(path)
        elif p.parts[:1] == ("depot",) and p.suffix == ".py":
            test = Path("tests") / f"test_{p.stem}.py"
            if test.exists():
                found.add(str(test))
    return sorted(f for f in found if Path(f).exists())


def main() -> int:
    tests = tests_for(changed())
    if not tests:
        print("No tests cover your changes.")
        return 0
    print("Running", " ".join(tests), flush=True)
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests]).returncode


if __name__ == "__main__":
    sys.exit(main())
