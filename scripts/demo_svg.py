"""Render docs/demo.svg: a terminal picture of `ensemble up` and `ensemble demo`, from a real run.

The commands run in a throwaway repository with their own config and data folders; temporary paths
and the port are replaced with the ones a reader would see. Re-run after changing what `up` or `demo`
print:

    python scripts/demo_svg.py [--out docs/demo.svg]
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENSEMBLE = shutil.which("ensemble", path=str(Path(sys.executable).parent)) or "ensemble"
CART = """def total(items):
    subtotal = sum(i.price * i.qty for i in items)
    tax = subtotal * 0.2
    return subtotal + tax
"""
WIDTH = 104  # characters per line before wrapping
FONT = 13
CHAR = 7.83  # advance of one character at FONT px in a typical monospace font
LINE = 18


def run(tmp: Path) -> list[tuple[str, str]]:
    """(command, output) for each step, with temporary paths and the port replaced."""
    repo = tmp / "shop"
    (repo / "shop").mkdir(parents=True)
    (repo / "shop" / "cart.py").write_text(CART)
    git = {"GIT_AUTHOR_NAME": "alex", "GIT_AUTHOR_EMAIL": "alex@example.com"}
    git |= {"GIT_COMMITTER_NAME": "alex", "GIT_COMMITTER_EMAIL": "alex@example.com"}
    env = {
        "HOME": str(tmp),
        "PATH": f"{Path(ENSEMBLE).parent}:/usr/bin:/bin",
        "XDG_CONFIG_HOME": str(tmp / ".config"),
        "XDG_DATA_HOME": str(tmp / ".local" / "share"),
        "NO_COLOR": "1",
        "ENSEMBLE_DAEMON": "off",
        **git,
    }
    for args in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-qm", "init"]):
        subprocess.run(args, cwd=repo, env=env, check=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    steps = [["ensemble", "up", "--agents", "none"], ["ensemble", "demo"]]
    shown: list[tuple[str, str]] = []
    try:
        for step in steps:
            cmd = [ENSEMBLE, *step[1:]]
            if step[1] == "up":
                cmd += ["--port", str(port), "--as", "alex"]
            res = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, check=False)
            if res.returncode:
                raise SystemExit(f"{' '.join(step)} failed:\n{res.stdout}{res.stderr}")
            text = res.stdout.replace(str(repo), "~/shop").replace(str(tmp), "~").replace(f":{port}", ":8787")
            shown.append((" ".join(step), text.rstrip()))
    finally:
        subprocess.run([ENSEMBLE, "demo", "--stop"], cwd=repo, env=env, capture_output=True, check=False)
        subprocess.run([ENSEMBLE, "down"], cwd=repo, env=env, capture_output=True, check=False)
    return shown


def keep(command: str, out: str) -> list[str]:
    """The lines worth showing: everything `demo` says, and `up`'s summary without the long tail."""
    lines = out.splitlines()
    if command.endswith(" up --agents none"):
        lines = [line for line in lines if line.startswith(("✓", "Ready"))]
        lines.append("  see it work:  ensemble demo")
    return lines


def wrap(line: str) -> list[str]:
    if len(line) <= WIDTH:
        return [line]
    indent = re.match(r"\s*(?:│ |- )?\s*", line)
    pad = " " * len(indent[0]) if indent else ""
    if line.lstrip().startswith("│"):
        pad = line[: line.index("│") + 2] + "  "
    elif line.startswith("✓"):
        pad = "  "
    return textwrap.wrap(line, WIDTH, subsequent_indent=pad, break_long_words=False, drop_whitespace=True)


def svg(steps: list[tuple[str, str]]) -> str:
    rows: list[tuple[str, str]] = []  # (kind, text)
    for i, (command, out) in enumerate(steps):
        if i:
            rows.append(("blank", ""))
        rows.append(("prompt", command.replace("ensemble up --agents none", "ensemble up")))
        for line in keep(command, out):
            for part in wrap(line):
                kind = "ok" if part.startswith("✓") else "quote" if "│" in part else "text"
                kind = "heading" if part.endswith(":") and not part.startswith(" ") else kind
                rows.append((kind, part))
    width = int(WIDTH * CHAR + 48)
    height = 52 + LINE * len(rows) + 20
    colors = {
        "prompt": "#e6edf3",
        "ok": "#7ee787",
        "quote": "#f2cc60",
        "heading": "#79c0ff",
        "text": "#c9d1d9",
        "blank": "#c9d1d9",
    }
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'role="img" aria-label="ensemble up, then ensemble demo: the warning an agent gets before editing a '
        "function a teammate's agent just changed\">",
        f'<rect width="{width}" height="{height}" rx="10" fill="#0d1117"/>',
        '<circle cx="22" cy="20" r="6" fill="#ff5f56"/><circle cx="42" cy="20" r="6" fill="#ffbd2e"/>'
        '<circle cx="62" cy="20" r="6" fill="#27c93f"/>',
        f'<g font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="{FONT}" '
        'xml:space="preserve" style="white-space:pre">',
    ]
    y = 52
    for kind, text in rows:
        if kind == "prompt":
            out.append(
                f'<text x="24" y="{y}"><tspan fill="#7ee787">~/shop $</tspan> '
                f'<tspan fill="{colors[kind]}" font-weight="bold">{escape(text)}</tspan></text>'
            )
        elif text:
            shown = escape(text).replace("  ", "\u00a0\u00a0")  # some renderers drop plain runs of spaces
            out.append(f'<text x="24" y="{y}" fill="{colors[kind]}">{shown}</text>')
        y += LINE
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "demo.svg")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="ensemble-demo-") as tmp:
        steps = run(Path(os.path.realpath(tmp)))
    args.out.write_text(svg(steps))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
