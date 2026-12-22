#!/usr/bin/env python3
"""How well Ensemble's code intelligence reads each language, against hand labels.

The corpus (``evals/codeintel/corpus``) holds realistic files full of the constructs that trip up
pattern matching: multi-line signatures, generics, decorators and annotations, braces in strings,
comments, template literals, JSX and text blocks, constructors, nested and anonymous classes, and
imports through path aliases, go.mod and same-package references. ``evals/codeintel/labels.py`` says
what a correct answer is. Python is parsed exactly (``ast``) and serves as the reference.

Six measures per language:

* definitions found (precision / recall of qualified names);
* probes: the innermost definition an edit on a given line touches (accuracy);
* headers: the header line shown to teammates (exact match);
* public API: which definitions count as callable from other files (precision / recall);
* imports: the repo files the file depends on (precision / recall);
* interface changes reported for real edits (exact match per edit).

    python scripts/eval_codeintel.py [--show] [--require 0.95]
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals" / "codeintel"))

from labels import ALL, HELD_OUT, HELD_OUT_2, FileLabels  # noqa: E402

from ensemble.codeintel import definitions, extract_imports, interface_changes, signatures, symbols_at  # noqa: E402
from ensemble.codeintel.symbols import public_definitions  # noqa: E402

CORPUS = ROOT / "evals" / "codeintel" / "corpus"
MEASURES = ("definitions", "probes", "headers", "public", "imports", "edits")


class Score:
    def __init__(self) -> None:
        self.hit = self.found = self.expected = 0

    def add_sets(self, got: Iterable[object], want: Iterable[object]) -> tuple[set[object], set[object]]:
        g, w = set(got), set(want)
        self.hit += len(g & w)
        self.found += len(g)
        self.expected += len(w)
        return g - w, w - g

    def add(self, ok: bool) -> None:
        self.hit += int(ok)
        self.found += 1
        self.expected += 1

    def f1(self) -> float:
        p = self.hit / self.found if self.found else 1.0
        r = self.hit / self.expected if self.expected else 1.0
        return 2 * p * r / (p + r) if p + r else 0.0

    def cell(self) -> str:
        if self.found == self.expected == self.hit:
            return f"{self.hit}/{self.expected}"
        return f"{self.f1():.2f} ({self.hit}/{self.expected})"


def line_of(source: str, probe: str) -> int:
    hits = [i + 1 for i, line in enumerate(source.splitlines()) if probe in line]
    if len(hits) != 1:
        raise SystemExit(f"probe {probe!r} is on {len(hits)} lines, not one")
    return hits[0]


def evaluate(f: FileLabels, scores: dict[str, Score], misses: list[str]) -> None:
    root = CORPUS / f.root
    source = (root / f.path).read_text()
    where = f"{f.language} {f.path}"

    extra, missing = scores["definitions"].add_sets((d.name for d in definitions(source, f.path)), f.defs)
    if extra or missing:
        misses.append(f"{where} definitions: extra {sorted(extra)} missing {sorted(missing)}")  # type: ignore[type-var]

    for probe, want in f.probes:
        found = symbols_at(source, f.path, [(line_of(source, probe),) * 2])
        got = found[0] if found else None
        scores["probes"].add(got == want)
        if got != want:
            misses.append(f"{where} probe {probe!r}: got {got} want {want}")

    for name, want in f.headers.items():
        shown = signatures(source, f.path, [name])
        got = shown[0] if shown else None
        scores["headers"].add(got == want)
        if got != want:
            misses.append(f"{where} header {name}:\n      got  {got}\n      want {want}")

    extra, missing = scores["public"].add_sets(public_definitions(source, f.path), f.public)
    if extra or missing:
        misses.append(f"{where} public: extra {sorted(extra)} missing {sorted(missing)}")  # type: ignore[type-var]

    extra, missing = scores["imports"].add_sets(extract_imports(str(root), f.path, source), f.imports)
    if extra or missing:
        misses.append(f"{where} imports: extra {sorted(extra)} missing {sorted(missing)}")  # type: ignore[type-var]

    for edit in f.edits:
        if source.count(edit.old) != 1:
            raise SystemExit(f"{where} edit {edit.what!r}: its old text is not in the file exactly once")
        after = source.replace(edit.old, edit.new)
        got = {(str(c["symbol"]), str(c["kind"])) for c in interface_changes(f.path, [source], after)}
        got = {g for g in got if g[1] != "added"}
        scores["edits"].add(got == edit.expect)
        if got != edit.expect:
            misses.append(f"{where} edit {edit.what!r}: got {sorted(got)} want {sorted(edit.expect)}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--show", action="store_true", help="list every miss")
    p.add_argument("--require", type=float, default=0.0, help="fail unless every language's mean F1 reaches this")
    a = p.parse_args()
    misses: list[str] = []
    failed = False
    groups = (
        ("Corpus the readers were tuned on", ALL),
        ("Held out, first round (TypeScript fixed after it)", HELD_OUT),
        ("Held out, second round (CommonJS fixed after it)", HELD_OUT_2),
    )
    for title, files in groups:
        languages = list(dict.fromkeys(f.language for f in files))
        table: dict[str, dict[str, Score]] = {lang: {m: Score() for m in MEASURES} for lang in languages}
        for f in files:
            evaluate(f, table[f.language], misses)
        print(f"\n{title}\n")
        print("| Language | " + " | ".join(MEASURES) + " | mean F1 |")
        print("|---|" + "---|" * (len(MEASURES) + 1))
        for lang in languages:
            mean = sum(s.f1() for s in table[lang].values()) / len(MEASURES)
            failed = failed or mean < a.require
            print(f"| {lang} | " + " | ".join(table[lang][m].cell() for m in MEASURES) + f" | {mean:.2f} |")
    if a.show and misses:
        print("\nMisses:")
        for m in misses:
            print("  " + m)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
