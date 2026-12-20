# Semantic-conflict trial: work that collides without sharing files

The [team trial](TEAM_TRIAL.md) mostly had teammates edit the same files, which Ensemble sees
directly. This trial asks the harder question: when two agents' tasks touch *different* files but
need the same code or decide the same behaviour, does Ensemble notice, and does it change the result?

**Short answer.**
- **First round.** The semantic judge told the right partners about each other in 2 of 3 pairs, in
  every run, and every notice it sent was justified. It missed the third pair, because neither
  agent's intent mentioned the helper both were about to write. Duplicates came out the same with and
  without Ensemble.
- **What we changed.** Agents are now asked to name their helpers, and new work is compared with
  recently landed work.
- **Confirmation runs.** After those changes, the judge caught all three pairs in every concurrent
  run, and **no shared formatter was written twice in any of the 4 runs** (the duration formatter had
  been duplicated in every run of both arms before). In the staggered run, the second teammates were
  told about their partners' landed code and reused it.
- **Conflicts.** Across all six concurrent runs, Ensemble cut rejected pushes from 6.0 to 1.3 per
  run. Rebase conflicts dropped less clearly, from 15.5 to 11.8.

## Setup

Six headless Claude Code teammates (Claude Sonnet 5.5) each implement one feature in
[pallets/click](https://github.com/pallets/click) 8.5.1 and push it to a shared private `origin`.
Prompt, tools, model and budget are those of the team trial. The tasks come in three pairs:

| Pair | Tasks (different files) | What they share |
|---|---|---|
| S | `click.Path(max_size=)` with errors like "1.5 MB"; progress bar `unit="bytes"` | a byte-size formatter, same spec in both tasks |
| D | progress bar `show_elapsed` ("2m 05s"); a `click.Duration` type whose errors show "2h 00m" | a compact duration formatter, same spec |
| C | respect `NO_COLOR`; respect `FORCE_COLOR` | the same color decision; neither task says which wins when both are set |

- **Ensemble arm:** a real server whose semantic judge runs through the Claude Code CLI
  (`ENSEMBLE_SEMANTIC=claude-code`, Claude Opus 5.5 at low effort).
- **Baseline arm:** no Ensemble.
- **Scoring:** 23 hidden acceptance tests (14 fail on 8.5.1, all pass on a reference
  implementation), Click's own suite, and a count of formatter implementations in the final code.

We ran two designs:
- **Staggered:** each partner started 2.5 minutes after the first.
- **Concurrent:** partners started 5 seconds apart.

## Results

**Concurrent, first round** (the design that matters: partners work at the same time). Means per run:

| Arm | Valid runs | Landed | Hidden tests | Rebase conflicts | Rejected pushes | Cost | Wall time |
|---|---|---|---|---|---|---|---|
| baseline | 2 | 6/6 | 100% | 15.5 | 6.0 | $2.06 | 2.0 min |
| ensemble | 3 | 6/6 | 100% | 9.7 | 1.3 | $2.17 | 3.7 min |

A third baseline run was cut short by the account's usage limit and is left out.

| Pair | Judge told the partners | Partners messaged each other | Formatters in the final code (ensemble / baseline) |
|---|---|---|---|
| S (sizes) | 3 of 3 runs | 3 of 3 | 1, 1, 1 / 1, 1 |
| D (durations) | 0 of 3 | 0 of 3 | 2, 2, 2 / 2, 2 |
| C (colors) | 3 of 3 | 3 of 3 | in every run of both arms `NO_COLOR` wins when both are set |

**Staggered** (each first teammate landed before its partner started). All runs landed 6/6 with every
hidden test passing. The judge told no pair: it only compared live work, and the first teammate's
work was already done. The byte-size formatter was duplicated in 2 of 3 runs (once with Ensemble,
once without). The second agent wrote its own instead of reusing the one landed minutes earlier.

**The judge.**
- **Partner notices:** it sent 3 per run, to S, to C, and to the two progress-bar tasks of S and D,
  which really did edit the same signatures and conflicted on rebase. Every one was justified.
- **Reasons quoted:** for example, "Both need human-readable byte-size formatting, so the size helper
  Alice is adding in types.py may be duplicated by Bob's format_pos byte display", and "Both change the
  color=None branch of should_strip_ansi with opposing environment variables, so NO_COLOR vs
  FORCE_COLOR precedence must be agreed."
- **Misses:** it missed pair D both times, and in that pair's intents ("show_elapsed,
  format_elapsed()" and "New Duration class in types.py") nothing says a duration formatter will be
  written. A judge that sees only intents cannot find what the intents leave out.
- **Changelog noise:** in the staggered runs, one notice was about a shared `CHANGES.md` section
  only, which is the noise the file-overlap rules already ignore.
- **Speed and cost:** about 3–5 s per check through the CLI, a cent or less each.

**Confirmation runs, after the changes below** (Ensemble arm only; the product changes don't touch
the baseline, so the baseline runs above still apply):

| Run | Design | Judge told | Size formatters | Duration formatters | Conflicts | Rejected pushes |
|---|---|---|---|---|---|---|
| 4 | concurrent | S, D, C | 1 | 1 | 14 | 2 |
| 5 | concurrent | S, D, C | 1 | 1 | 11 | 0 |
| 6 | concurrent | S, D, C | 1 | 1 | 17 | 2 |
| 7 | staggered | S, C (as landed work) | 1 | 1 | 4 | 1 |

- **Helpers named.** Every intent now named its helper, for example *"a compact duration formatter
  helper (`_format_duration`: 45s / 2m 05s / 1h 02m / 3d 04h)"*.
- **Pair D caught.** The judge's reason: *"Both add the same compact duration formatter with
  identical output formats, in types.py and _termui_impl.py respectively, so one shared helper should
  be agreed on."*
- **Landed work reused.** In the staggered run, bob was told *"Already landed alice's «Add max_size
  to click.Path»"* and reused her `_format_size`; frank built on erin's landed `NO_COLOR` logic.
- **Pooled conflicts.** Over all six concurrent Ensemble runs: 11.8 rebase conflicts and 1.3
  rejected pushes per run, against 15.5 and 6.0 without Ensemble.

## What we changed

1. **Model judges run in the background.** Declaring an intent returns at once with the file
   overlaps; the model's findings reach both agents as notifications. Before, a slow model could take
   longer than the client's 10-second timeout.
2. **`ENSEMBLE_SEMANTIC=claude-code`.** The judge can run through the Claude Code CLI and its login,
   for people with Claude Code but no API key. The model gets no tools, MCP servers or settings.
3. **Agents name their helpers.** `declare_intent` and the session briefing now ask for "any helper
   or utility you will write", the information the judge lacked for pair D.
4. **Recently landed work is compared too.** New work is also judged against intents finished in the
   last two hours. A match tells the new work's author that the code has landed and to reuse it.
   This was the staggered-design duplicate.
5. **Changelogs are out of the judge's view.** Changelog-like paths are removed from what it sees,
   and its instructions say shared changelog entries are not a conflict.

Items 3 to 5 come from this trial. The confirmation runs above tested them.

## Agents that declare nothing

Agents don't always declare intents. To test that case, 4 more concurrent runs blocked the
`declare_intent` and `update_intent` MCP tools (`run.py --no-declare`), so the only intents were the
ones Ensemble infers from each agent's prompt, files and signatures. No agent declared through the
CLI either: all 24 intents were inferred.

| Runs | Pairs told | Other notices | Size / duration formatters | Pairs talked | Conflicts | Rejected pushes |
|---|---|---|---|---|---|---|
| 8, 9 (first version) | 1 of 3 per run | 0 | 1 / 1 in both | all 3 | 12, 12 | 2, 1 |
| 10, 11 (after the fixes below) | 3 of 3 in both | 4, 7 | 1 / 1 in both | all 3 | 14, 11 | 2, 2 |

The first version missed most pairs for two reasons. The prompt was cut to 280 characters, so the judge
saw only the trial's preamble ("You are alice, one of 6 developers…") and not the task. And a changed
intent was judged again at most every two minutes and only on a later edit, while these agents
finished in about two minutes. The fixes share up to 1000 characters of the prompt and judge a
changed intent again after 30 seconds, without waiting for another edit. After them, the judge told every
pair in both runs, with reasons such as "Both add a private helper that formats byte counts as
human-readable decimal sizes (`_format_size` in types.py vs `_format_bytes` in _termui_impl.py)". The other
notices were mostly real overlaps that the pairs do not cover: bob and carol both add a keyword argument to
every `click.progressbar` overload.

No run duplicated a formatter, before or after the fixes. In these runs that came from the agents messaging
each other as much as from the judge. A long prompt's first sentence also made a poor title (every
inferred intent was "Everyone shares one remote…"). A prompt over 200 characters is now titled from its
code instead, e.g. "Editing termui.py, _fmt.py (ProgressBar.eta, format_duration)".

## What this does and doesn't show

- **Few runs.** The baseline has 2 valid concurrent runs and 1 staggered run. Fewer rejected pushes is a
  consistent effect (6.0 vs 0–3 per run). The duplicate result (2 of 2 baseline runs and 3 of 3
  early Ensemble runs duplicated a formatter; 0 of 4 after the changes) is clear for this task set
  but small.
- **Part of the effect is the agents talking.** Once intents name helpers, agents also read each
  other's intents in the team briefing and offer to share ("tell me so we share it"). The judge and
  the better intents work together; this trial does not separate them.
- **The tasks are small.** Each teammate finished in 1–3 minutes. With longer tasks, the window in
  which partners duplicate each other's work without seeing it is longer. This trial does not measure
  that.
- **The pair D miss is about intent quality.** The fix asks agents for better intents. Whether they
  comply needs another run.
- **Scale and models.** Each design ran on one machine, one model and 3 + 3 runs or fewer.

## Running it

See [evals/semantic_trial/README.md](../evals/semantic_trial/README.md). Raw scores, with join codes
and paths removed, are in [evals/semantic_trial/results/](../evals/semantic_trial/results/). The
whole trial cost about $35 in teammate sessions (first round $17, confirmation $9, no-declare runs
$9), plus about $1 of judge calls.
