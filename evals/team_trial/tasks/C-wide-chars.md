# Measure terminal width of wide and combining characters correctly

`click._compat.term_len` returns `len(strip_ansi(x))`, so CJK text and emoji, which take
two terminal columns, are measured as one, and combining accents, which take none, as one.
This misaligns help text and progress bar labels.

- Make `term_len` return the number of terminal columns:
  - East Asian Wide (`W`) and Fullwidth (`F`) characters count 2 (`unicodedata.east_asian_width`);
  - combining characters (`unicodedata.combining(c) != 0`), zero-width space/joiner/non-joiner
    (U+200B, U+200C, U+200D) and variation selectors (U+FE00..U+FE0F) count 0;
  - everything else counts 1; ANSI escapes are still stripped first.
- Keep it fast for plain ASCII text (it is called a lot): return `len(...)` directly when the
  stripped string is ASCII.
- Add tests, including one that shows help text with a CJK option help line wrapping correctly.
- Add an entry to `CHANGES.md` under a `## Version 8.6.0` section with `Unreleased`.
