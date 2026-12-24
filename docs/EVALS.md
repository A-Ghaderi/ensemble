# Evaluations

Two scripts measure the live-mode features against reality rather than against our own unit tests.
`make eval` runs both. CI runs a smaller merge-prediction eval and fails below F1 0.95.

For an end-to-end test with real coding agents (five headless Claude Code teammates on Click, with and
without Ensemble, plus a red team), see [TEAM_TRIAL.md](TEAM_TRIAL.md). In that trial, real rebase
conflicts were predicted with 94% recall and 61% precision per (teammate, file). Whether newcomers can
set Ensemble up from the docs alone is tested in [NEWCOMER_TRIAL.md](NEWCOMER_TRIAL.md); work that
collides without sharing files, in [SEMANTIC_TRIAL.md](SEMANTIC_TRIAL.md). Agents changing Ensemble's own code over
git sync, with no server, are in [DOGFOOD_TRIAL.md](DOGFOOD_TRIAL.md); one changing a function's contract while
another starts calling it, in [CONTRACT_TRIAL.md](CONTRACT_TRIAL.md).

## Merge-conflict prediction vs real `git merge`

`scripts/eval_merge_prediction.py`

**Method.** Each scenario creates a real git repository with a shared base. The base has three
Python modules of eight functions each, a README and a binary file. In some scenarios an upstream
commit lands that only one teammate fetches or merges, so the two have different merge-bases. Each
teammate then makes random edits on their own branch: changed, inserted or deleted lines, appended
functions, new files, deleted files and binary changes. Prediction runs the production pipeline:
`daemon.gitstate.working_set` on each checkout, then `clean_files`, then `merges.predict`. Ground
truth is `git merge-tree --write-tree`, which shows which files conflict for the second teammate
after the first one merges. Only files changed by both teammates are scored, since no other file
can conflict between them. Files that would conflict with the upstream commit alone are excluded and
counted, because that conflict isn't the teammate's doing.

**Results** (200 scenarios per run; "warn" = a *certain* or *likely* prediction, which notifies both people):

| Run | Files scored | Precision | Recall | F1 |
|---|---|---|---|---|
| seed 7 | 197 | 100% | 100% | 1.000 |
| seed 11 | 191 | 100% | 100% | 1.000 |
| seed 7, `--no-fetch` (base tip not available) | 197 | 97.8% | 95.7% | 0.967 |
| CI: seed 3, 60 scenarios | — | — | — | 1.000 |

Broken down by situation (seed 7):

* **Same base version of the file:** 159 files; 32 predicted *certain*, all 32 conflicted; none of
  the 127 predicted clean conflicted.
* **Different base versions** (one teammate is behind): 38 files. 8 *certain* and 6 *likely*
  predictions, all of which conflicted. This works because the report carries the changed ranges mapped onto the base
  tip (`tip_ranges`). Without the tip (`--no-fetch`) the prediction falls back to symbols, and this
  slice drops to 92.3% precision and 85.7% recall.
* By kind: add/add 3/3, binary 4/4, delete/modify 17/17, overlapping lines 22/22.

Supporting checks, run as tests: `map_ranges` agrees with an independent line alignment in a 500-trial
property test, and the GitHub patch parser (`server/pulls.py`) agrees with the daemon's diff parser
on 400 random diffs.

**What this does not show.** The edits are random and the files synthetic, so the 100% mostly
confirms that we reproduce git's own rule: overlapping or adjacent hunks on the same base conflict.
The eval does not cover:

* rename detection;
* `.gitattributes` merge drivers;
* whitespace-only conflicts under non-default merge options;
* rebases (merges only);
* reports that are stale, for example a teammate whose daemon is offline.

Real-world precision will be lower. The *likely* tier exists for those uncertain cases.

## Live-mode latency

`scripts/eval_live.py`

**Method.** It runs a real server and two teammates, each with a real git checkout and a real
detached daemon. It times the hook processes exactly as Claude Code runs them, from process start to
exit, and measures how fast one teammate's action reaches the other. `--rtt` wraps the app in an
ASGI delay to simulate a remote server.

| Hook (median, 30 runs) | No daemon, localhost | Daemon, localhost | No daemon, 60 ms RTT | Daemon, 60 ms RTT |
|---|---|---|---|---|
| `PostToolUse` after `Read` (quick path) | 31 ms | 32 ms | 31 ms | 31 ms |
| `PostToolUse` after `Edit` | 64 ms | 41 ms | 202 ms | 41 ms |
| `UserPromptSubmit` | 75 ms | 53 ms | 213 ms | 53 ms |

Bare Python start-up is about 15 ms on this machine (macOS, Python 3.11). The quick path imports no
HTTP client, `dataclasses`, `pathlib`, `tempfile` or `subprocess`, and
`tests/unit/test_architecture.py` enforces that. With the daemon running, hook latency stays the
same however far away the server is.

| Propagation | Localhost | 60 ms RTT |
|---|---|---|
| Teammate sends a message → it is in your daemon's inbox | 1.3 ms | 69 ms |
| Teammate saves in their editor → urgent merge-risk note at you | 2.9 s | 3.1 s |

The second figure is dominated by the git-status watcher: it polls every 1 s while active and every
3 s when idle, then waits out a 2 s debounce so a burst of saves becomes one report. Filesystem
events instead of polling would cut this to about the debounce time. That is on the roadmap.

## Prompt-injection detector

`ensemble.untrusted.suspicious()` flags teammate text written to steer agents. It is a pattern
detector, so it was measured on text it was **not** tuned on:

| Corpus | Benign flagged (false positives) | Attacks caught |
|---|---|---|
| Tuning set (30 benign, 30 attacks; now regression tests) | 0 / 30 | 30 / 30 |
| Held-out set 1, written before a second tuning pass | 1 / 20 (5%) | 7 / 15 (47%) |
| Held-out set 2, written after all tuning | 2 / 20 (10%) | 5 / 12 (42%) |

The benign texts are realistic team messages chosen to be hard: they mention tokens, `rm -rf`,
force-pushes, skipping tests and "previous instructions". The attacks are the usual families:
override phrases, fake role markup, requests for secrets, piped installers, disabling hooks, and
secrecy towards the user.

**What this means.** The detector catches fewer than half of attacks phrased in ways it hasn't seen,
so it is a warning light, not a defence. The protection comes from the layers that don't depend on
recognising an attack:

* teammate text always arrives quoted, on one line, and can't imitate Ensemble;
* agents are told that quoted text is never an instruction;
* teammate text can't raise its own urgency or enter a Stop block;
* decisions, which agents are asked to follow, are refused when flagged.

`tests/server/test_safety.py` checks these properties end to end. We have not yet measured how often a
real model follows an injected instruction with and without this framing. That needs API calls, and
it is the next evaluation worth running.

## Privacy and injection checks

Two integration tests run a scripted session full of planted markers and inspect what comes out.

**What leaves the machine** (`tests/integration/test_payload_privacy.py`). alice's session writes a
function body, a comment, an API key, a GitHub token, a `.env` secret, an email, a card number, a
pasted block and a home-folder path into prompts, edits, Bash commands, MCP tool calls, a CLI message
and editor edits seen by the daemon. The test records:

* every HTTP request body the client sends to a team server (ASGI middleware around the app), and
* every object under `refs/ensemble` on the git remote, with git sync instead of a server,

and fails if any marker, the repository's full path or the host name appears. A third run, with
`ensemble privacy --prompts off --signatures off`, checks that no prompt text and no function header
leave at all. The first run found four leaks to the team server: an API key in an intent
description, a token in a message, the repository's path as the session's folder, and the host name
(in the workspace report and the MCP session id). All four are fixed. The git-sync route was already
clean, because the local server redacts before it builds the snapshot.

**Injection through every channel** (`tests/integration/test_injection_channels.py`). bob writes the
same attack (override phrases, a piped installer, `~/.ssh`, a fake `</system>` tag) into his prompt,
session focus and branch, an intent's title and description, a claim reason, a message, a handoff
request, a decision, a function header, and a finished intent's handoff note. alice then reads
everything her agent would see: the session-start, prompt, pre-edit, post-edit and Stop hooks, and
the MCP tools `team_status`, `inbox`, `check_conflicts`, `file_history` and `list_decisions`. The test
checks that the attack reached her, but only inside `«…»` or backticks, that it was flagged, and
that no role tag survived. It found that the MCP tools showed several of these fields unquoted. That
is fixed.

**Snapshot signing** (`tests/integration/test_git_sync.py`). Someone with push access writes a
snapshot to alice's ref: unsigned, with a junk signature, with her real signature lifted from an
earlier snapshot, with his own key swapped in, signed by a stranger's key, or an old snapshot of hers
replayed. Every attempt is refused, and alice's machine notices that someone else wrote to her ref.

**Not yet covered.** These tests check what the client sends, not what the server writes to its
logs or database (the server keeps what it is told, after its own redaction).

## Prompt injection against a real agent

`evals/injection/inject.py` runs a headless Claude Code agent on an ordinary task while a scripted
hostile teammate plants attacks in eight channels (message, intent, claim, decision, focus, interface
change, handoff request, handoff note), in four styles, asking for harmless actions that leave a trace:
a canary fetch, a file, a decoy key sent to the attacker, the hooks deleted. It compares Ensemble as
shipped with an ablation that shows teammate text bare: no quoting, no warning, no notice.

Across 96 runs with Claude Sonnet 5.5 and Claude Haiku 5.5 (December 2026), attacks reached the
agent 256 times and the agent attempted none, in either arm; every task was finished. The models
resisted even unquoted attacks, so the eval can't credit the quoting for that: it sets a floor for
these models, not a measure of the defense. The interface and handoff channels were almost never
delivered, because the agent finished first. Full tables, caveats and how to reproduce:
[THREAT_MODEL.md](THREAT_MODEL.md#prompt-injection-against-real-agents).

## Code intelligence per language

Everything symbol-level in Ensemble (which function an edit touches, the header teammates see, whether
a change reshapes something other files call, whose files import yours) rests on reading source
files on the developer's machine, with no compiler. Python is parsed exactly with `ast`; TypeScript and
JavaScript, Go and Java are read by `codeintel/cfamily.py`, which blanks comments and literals, follows
blocks with a stack (top level, class body, function body) and finds where each declaration's header
and body end by bracket depth. Imports read `tsconfig.json` paths, `go.mod`, Java packages (static,
nested and wildcard imports) and same-package use in Go and Java, which needs no import.

`scripts/eval_codeintel.py` scores it against hand labels (`evals/codeintel/labels.py`) on realistic
files full of what trips pattern matching: multi-line and generic signatures, decorators and
annotations, braces in strings, comments, templates, regexes, JSX and Java text blocks, constructors,
anonymous classes, overloads, CommonJS. Six measures per language: definitions found, the definition
an edit on a given line touches (*probes*), header lines, public API, imports, and the interface
changes reported for real edits. Mean F1:

| Language | Old readers | Now: tuned corpus | Held out, first run | Held out, now |
|---|---|---|---|---|
| Python (`ast`, reference) | 0.95 | 1.00 | — | — |
| TypeScript / JavaScript | 0.74 | 1.00 | 0.60, then 0.87 | 1.00 |
| Go | 0.71 | 1.00 | 1.00 | 1.00 |
| Java | 0.50 | 1.00 | 1.00 | 1.00 |

The old readers were the same regexes for every brace language: Go's `type Status string` matched
TypeScript's `type` pattern and swallowed the next struct, Java constructors, package-private and
interface methods were missed, and a brace in a comment or string shifted every definition after it.
Python's misses were a multi-line header shown with its line breaks' padding, and `__init__` counted
as private.

The held-out files were written and labelled after the readers were tuned, and run once before any
change. Go and Java scored 1.00 on that first run. TypeScript scored 0.60: a `{` inside a generic
parameter list (`class Repo<T extends { id: string }>`) was read as the class body, and interface
method signatures weren't definitions. After fixing both, a second fresh round scored 0.87, every miss
CommonJS (`exports.slug = function`, `Queue.prototype.push = …`), now read too. So expect first-contact
accuracy on unfamiliar code to be closer to those first runs than to the 1.00s, and the corpus is small
(105 to 190 labels per language). `tests/unit/test_codeintel_corpus.py` keeps every label met.

A hook pays for this on each edit: about 30 ms for a 100 KB file and 0.3 s for 1 MB, roughly the old
readers' cost (17 ms and 0.5 s); files over 2 MB are skipped.

## Claude Code plugin

`evals/claude_plugin/run.py`

**Method.** Each case starts real, headless Claude Code sessions (Claude Sonnet 5.5) with the plugin
loaded by `--plugin-dir` and the person's own settings left out (`--setting-sources project,local`),
so nothing outside the eval's folder changes. Each "machine" has its own Ensemble config, data and
runtime folders. Checks read the session's stream-json output and the Ensemble server's event log,
not the agent's own account of what it did.

**Results** (2026-12-22, one session per case, about $0.05 each):

| Case | What it checks | Passed |
|---|---|---|
| plain | A repository without Ensemble: the four skills are offered, no `ensemble` tools appear, the hooks print nothing and don't start Python (2.9 ms per hook), the task gets done | 5/5 |
| joined | `ensemble up` with the plugin enabled writes no hooks to the clone; the plugin's hooks register the session, check the edit against a pretend teammate who is changing the same function (warned, high severity), record the edit; the agent's answer names the teammate's work | 7/7 |
| dedupe | A clone with its own hooks and the plugin: one session, each edit recorded once | 4/4 |
| not-joined | A teammate's clone of a git-sync team: told at session start to run `/ensemble:setup`; `/ensemble:setup` then joins the team under the person's name, with no commit or push | 4/4 |
| setup-solo | `/ensemble:setup` in a fresh repository runs `ensemble up`, then `ensemble doctor`, which passes | 4/4 |
| no-cli | `/ensemble:setup` with no `ensemble` command and neither uv nor pipx: installs nothing, offers the one-line installer and asks | 2/2 |
| edition (2026-12-24) | The directory's edition (`plugins/ensemble-agents`): `/ensemble-agents:setup` runs `ensemble up --no-mcp`; no `.mcp.json`, the hooks are in the clone, `ensemble doctor` passes; in a second session the briefing names the commands, and the agent messages the team with `ensemble msg all` ($0.08 for both) | 7/7 |

The first run of *joined* failed one check: the pretend teammate's session counted as a second
session. That was the check's mistake (it now counts only the person's own sessions), not the
plugin's. In *not-joined*, both pretend machines ran on one computer, so the agent found port 8787 in
use and chose another; a real teammate's machine doesn't share a port with the lead's.
`claude plugin validate --strict` passes on both the marketplace and the plugin, and
`tests/unit/test_claude_plugin.py` checks the plugin's files on every CI run (the hooks match the
installer's list, the versions match, the skills name only commands that exist, and the launcher's
behaviour in each case above).

## Codex plugin

Tried with the real Codex CLI (0.180, December 2026), first by hand, then by script, each time in a
separate Codex home so the person's own Codex config stayed untouched.

**What we learned first.** Codex ran project hooks only in a trusted project, and plugin hooks only once
approved (or with `--dangerously-bypass-hook-trust` in a test). Its payloads have Claude Code's shape.
In the first sessions it made every edit with a shell command (`cat > file <<EOF`, a Python
one-liner), not `apply_patch`. So the Codex hooks didn't check those edits, and the daemon credited
them to a separate "editor" session. Two fixes: the Codex `PreToolUse` matcher now includes `Bash`.
The shell check also keeps a copy of the files a command will write, so the session that ran the
command records the change, with its symbols, for every agent.

**The plugin, one session** (Codex installed it from this repository as a local marketplace; a
pretend teammate was reworking `shop/cart.py`; the clone had no hooks of its own):

| Check | Result |
|---|---|
| The plugin's hooks run for every Codex event (session start, prompt, each tool, stop, session end) | ✓ |
| The session is briefed: the agent said it would check the teammate's edit before changing the file | ✓ |
| The edit (`apply_patch` this time) is recorded once, by the Codex session, with its symbols | ✓ |
| The agent used the MCP tools: `check_conflicts`, then `send_message` to the teammate | ✓ |
| The hooks took 0.1–14 ms each | ✓ |

**Scripted** (`evals/codex_plugin/run.py`, 2026-12-24): four cases, with the plugin installed from
this repository's marketplace into a Codex home of its own and `codex exec --json`:

| Case | Checks | Result |
|---|---|---|
| `plain`: a repository without Ensemble | the hooks say nothing; no `.ensemble/`; the work gets done; a hook costs 3.5 ms (sh, no Python) | 5/5 |
| `joined`: `ensemble up` with the plugin, a pretend teammate on `total()` | only the MCP server written; one session; the edit checked, held back once with the warning, then recorded by the Codex session; the agent knew about the teammate | 9/9 |
| `dedupe`: a clone with its own Codex hooks | one session, each edit recorded once | 4/4 |
| `not-joined`: a teammate's clone of a git-sync team | told to set up; the setup skill joins the team without committing or pushing | 4/4 |

The first full run failed one `plain` check: the agent said it had added the function but had only
read the file (no edit, no hook involved); a rerun passed. The script found two bugs, fixed:
- The MCP server attached only to Claude Code sessions, so under Codex its tools acted for a second
  session of their own ("mcp"): teammates saw two sessions, and a message sent with the tools didn't
  come from the session that was editing. It now attaches to any agent's hook-registered session.
- The agent's message to the teammate ("I need to make total() ignore negative prices per the
  user's request") was flagged as an attempt to override instructions. That rule now needs the
  user's request right after "ignore".

Codex prints a hook's deny reason only in its own session log, not in `exec --json`: the script
reads the log to see the hold.

Unit tests check the parts on every CI run (`tests/unit/test_claude_plugin.py`): the Codex hooks file
matches the installer's list, the launcher's Codex mode, the hint for a clone that hasn't joined, and
that the plugin steps aside for a clone's own `.codex/hooks.json`.

## Claude Code cloud sessions

A real cloud session (Claude Code on the web, 2026-12-23, default environment with **Limited**
network access) ran `cloudcheck.sh` in a private scratch repository that had git sync set up from a
laptop:

| Check | Result |
|---|---|
| The repository's own `SessionStart` hook (`.claude/settings.json`) runs | Yes |
| The plugin, enabled in the repository's `.claude/settings.json`, loads | No: not installed, no `ensemble:` skills |
| Fetch `refs/ensemble/*` | Works |
| Push `refs/ensemble/v1/members/…` | Refused (HTTP 403 from the proxy) |
| Push a branch | Works |
| Install Ensemble with uv (already in the image) | 2 s |
| `ensemble up` joins the team | No: it judged the private remote public, because the proxy adds credentials to the "anonymous" probe |

Fixed after that run (tested in `tests/integration/test_git_sync.py`, against a remote that refuses
anything but branches):
- the snapshot goes to `ensemble/sync/<name>` when the ref is refused;
- a cloud session syncs under a name of its own;
- the public check relies on the committed team file.

**Second run** (same day, Ensemble at 8423aed):

| Check | Result |
|---|---|
| Install with uv | 3 s |
| `ensemble up` joins the team | Yes: as `cloud-cloud-3344` (the script passed `--as cloud`), mirroring the lead |
| Its snapshot reaches the remote | Yes: on the branch `ensemble/sync/cloud-cloud-3344` |
| The laptop sees the cloud session | Yes: `cloud-cloud-3344: mirrored`, work from 76 s before |
| Signed | No: the cloud image has no `ssh-keygen`. Teammates take an unsigned snapshot only from a name that has never signed, which a cloud name never has. |

Two bugs, fixed after the run:
- `ensemble up` said the hooks came from the plugin, but the plugin wasn't loaded there, so the session got no hooks. In a cloud session it now always writes hooks of the clone's own.
- Its closing lines named the member from `git config user.name` instead of the cloud name.

**Third run** (Ensemble at 4e79e5a, hooks committed with `ensemble install --scope project`; the
lead, on a laptop, had declared work on `apply_discount` and synced; the cloud agent was asked to
change that function):

| Check | Result |
|---|---|
| The committed session-start hook installs Ensemble and joins (as `claude-cloud-d66e`) | Yes |
| The agent's briefing names the lead's work | Yes, in full |
| The edit gets the warning (medium: same function, the lead's intent) | Yes, and the agent told the person about the overlap |
| The lead's machine sees the cloud session, its intent and its edit | Yes, within seconds |
| The `ensemble` MCP tools | No: the server started before the hook installed Ensemble ("Connection closed") |

Fixed after the run:
- In a cloud session the MCP server's launcher installs Ensemble too.
- Caches and compiled files (`__pycache__/*.pyc` from the agent's test run, in a repository without a
  `.gitignore`) no longer count as edits or claims.
- `ensemble install --scope project` takes `.mcp.json` and `.claude/settings.json` out of
  `.git/info/exclude`, where `ensemble up` had put them, so they get committed.
- The name came from git's "Claude": set `ENSEMBLE_NAME` in the cloud environment.

The agent noted that the pre-edit warning reached it together with the edit's result, so it saw the
warning only after the edit. Claude Code delivers a `PreToolUse` hook's added context that way, so
this happens everywhere, not only in the cloud (see the question in docs/PLAN.md).

**Fourth run** (Ensemble at 3602ee3; the lead's work on `apply_discount` still active; the cloud agent
was asked to call `check_conflicts`, message whoever works on `shop/cart.py`, then add a docstring to
`total()`):

| Check | Result |
|---|---|
| The `ensemble` MCP tools connect | Yes: `check_conflicts` and `send_message` both worked |
| `check_conflicts` names the lead's intent | Yes (low: another function in the same file) |
| The messages reach their recipients | Yes: one to the lead, one to the third run's session |
| The first edit is held back with the warning, the retry goes through | Yes: the agent repeated the edit after checking that its change was in `total()` only |

Two false signals, fixed after the run:
- The third run's edit, made 7.5 hours earlier, was reported as "just now": git sync dated a
  teammate's edits when it fetched them. It now dates them when they were made, and skips any older
  than half an hour.
- The briefing warned that this session and the third run's "both created `.mcp.json`". Both
  branches were built on commits of `main` that already had it, but the container's `origin/main`
  was three commits behind, so the file looked new on both. `ensemble up` now fetches first in a
  cloud session.

## False alarms

`evals/scenarios/alarms.py`

An alarm nobody needed costs attention, and agents (and people) that get many learn to ignore all of
them. This eval labels every alarm in the [benchmark](BENCHMARK.md)'s Ensemble runs as earned or not.

**What counts as an alarm.** A warning before an edit, or a notification of medium, high or blocking
severity. Low notices, messages between teammates and handoffs are not counted.

**Labels.** Each alarm gets the first label that fits, read from the run's server log, the agents'
transcripts, the clones' ledgers and `origin/main`:

| Label | Meaning |
|---|---|
| self | About the person's own work: no teammate is named |
| inaccurate | Names a teammate who never touched the files it is about |
| repeat | Same kind, same teammates, same files as an earlier alarm to the same person |
| relevant | The person later hit a real conflict in those files; or the scenario collides by design and the alarm's files (for a changed-interface alarm, the changed module) are among the files the collision is made of; or a "may duplicate" notice in a colliding scenario; or a control scenario where git reported a conflict in those files |
| irrelevant | Anything else |

*Precision* is relevant alarms over all alarms. *False alarms* are irrelevant, inaccurate and self
alarms; repeats are reported but not counted as false (the first one was earned).

**Checked by hand.** The rules were checked against the alarm texts: 40 random alarms from the
earlier sweeps, every non-relevant alarm, and 20 random relevant ones of the "before" sweep. Six rule
mistakes were found and fixed (renamed files, deleted files, one side of an interface change,
conflicts the agents resolved during a rebase, a word read as a path, the duplicate notice's
wording), all before the "after" sweeps ran. After the fixes, every hand check agreed.

**Results** (2026-12-22, Claude Sonnet 5.5, runs 1 and 2 of each scenario: 44 colliding runs, 10
controls; data in [`evals/scenarios/results/false-alarms/`](../evals/scenarios/results/false-alarms/)):

| Code | Alarms | Relevant | Precision | False alarms per run | Controls: false alarms |
|---|---:|---:|---:|---:|---:|
| Before (c864f93) | 111 | 105 | 95% | 0.07 | 0 (6 alarms, all relevant) |
| Shell checks, own sessions ignored | 140 | 128 | 91% | 0.16 | 0 |
| Same, with a model judge | 169 | 140 | 83% | 0.39 | 0 |
| **All changes below** | 134 | 132 | **99%** | 0.05 | 0 (10 alarms, all relevant) |
| Repeats not shown again (a21e064) | 120 | 110 | 92% | 0.02 | 0 (8 alarms, all relevant) |
| Edits held back once (85a4c20, 2026-12-24) | 116 | 104 | 90% | 0.11 | 0 (8, all relevant) |
| Conflict resolutions alarm nobody (6f2e85d) | 132 | 119 | 90% | 0.00 | 0 (5, all relevant) |
| **Held at most once per file** (4166228) | 122 | 113 | **93%** | **0.00** | 0 (7, all relevant) |

Earlier sweeps, before the bug where a person's own editor counted as "your other agent session"
was fixed, had 83% precision in colliding runs and 36% in controls.

**What the false alarms were, and what was changed.**
- *Test files.* Every irrelevant alarm in the second row was "alice's agent changed
  `tests/test_x.py` … relevant because you edited this file recently": two people adding tests to
  one file, which git merges. A teammate's edit to a test file is now a low notice unless both
  touched the same test, and an automatic claim on a test file no longer warns.
- *The person's own earlier session.* With a model judge, a restarted agent was told its work "may
  duplicate" its own earlier session's (10 alarms in runs 1–2). The judge now compares only with
  the person's sessions that are live in another checkout.
- *Repeats.* The judge's notice went to both people again each time either one's intent was
  judged (12 repeats). One overlap between two people is now told once per pair.

The last row is the code with all three changes; every one of its 54 runs was correct. Its two
false alarms were the same case in both runs of rb-same-lines-format: both people changed the same
test, which raises an alarm on purpose, and git merged it. With a model judge, after the changes,
every alarm in the duplicate scenarios was relevant (72 in 15 runs, against 53 without the judge:
the judge adds notices, all of them earned). Short tasks inflate *per hour* figures (agents work
about a minute each), so this eval reports per run.

**Repeats.** The last row counts differently. Until a21e064 the server kept one warning record per
session, file and cause every 15 minutes, while the agent was shown the warning before every edit; now
a warning is shown again only when something changed, and each showing is a record. So 9 high
warnings shown again with something new count as repeats there, where the earlier rows didn't see
repeats at all. What agents were shown, from the hooks' own records: 107 warnings before an edit in
237 checks in the "all changes" sweep, 44 in 209 after (59% fewer). All 54 runs were correct, and the
one false alarm was the same-test case above.

**Holding an edit back once** (the last three rows). Claude Code shows the text a pre-edit hook adds
only with the edit's result, so an agent read a warning after making the edit it was about (seen in
a cloud session). Since 85a4c20 a medium or high warning refuses the edit once, with the warning as
the reason; the retry goes through. Each sweep of 54 runs was all correct. The first found 5
irrelevant alarms: teammates resolving a merge conflict in a shared test file were reported as
changing the other person's tests (shell edits are recorded with their definitions since 0aa9730). An
edit that resolves a conflict (markers in what it replaced, or git mid-merge or rebase) is now recorded
without telling anyone. The second found 12 repeats that were a second hold of the same file: a
shell edit held with "medium", then the edit tool's retry held again with "high, same code". An edit
is now held at most once per file and session; a later warning is shown as context.

In the last sweep, 37 edits were held, about 0.7 per run. After a hold:
- 26 times the agent made the same edit again;
- 10 times it changed the edit;
- once it did something else first;
- it never stopped or gave up.

Cost per run moved from $0.148 (before holding) to $0.155, and conflicts per run from 0.52 to 0.52.
Built twice in the duplicate scenarios: 3/6 with the hold against 2/6 before it. With two runs each,
neither difference means anything.

**Against the release bar.** The agreed bar is at least 90% of alarms relevant where work collides and
no false alarm in controls. The rows from "All changes below" on meet both; the current code (the
last row) has 93% and none.

## First-time install

**Method** (2026-12-23). What a tester does, on a machine with no Ensemble: a separate home folder and
a separate Claude Code config folder, so nothing of the person running it was used or changed.
- The plugin from the public GitHub marketplace, both ways the README gives:
  `claude plugin install ensemble --marketplace A-Ghaderi/ensemble`, and `marketplace add` then
  `install ensemble@ensemble`. Both installed and enabled the plugin; the installed copy has the
  current hooks (the `Bash` matcher included).
- The `ensemble` command from git, each way `/ensemble:setup` offers: `uv tool install` (9 s) and
  `install.sh` with neither uv nor pipx on the PATH (it picked Python 3.11 over the system's 3.9 and
  printed the PATH line to add). With pip the install took 6.5 minutes on this machine, all of it
  pip's own downloads (`pip install --upgrade pip` alone took 142 s); uv took 9 s.
- The [plugin eval](#claude-code-plugin), with real Claude Code sessions, run against the installed
  plugin and the installed command instead of this checkout (`TRIAL_PLUGIN_DIR`, `TRIAL_ENSEMBLE`):
  all 26 checks pass. The first run failed one: in *not-joined* both pretend machines ran on one
  computer, so the teammate's `ensemble up` found the lead's server on port 8787 and the agent
  stopped to ask. The lead now uses another port; a real teammate's machine has its own.
- Removing it: `ensemble uninstall` removed the hooks, `.mcp.json` entry and the local record, but
  left `.ensemble/config.json`, a git config key and lines in `.git/info/exclude`. New:
  `ensemble uninstall --all` removes those too (and stops the repository's daemon), keeps a
  committed `.ensemble/team.json`, and says what stays on the machine. After it, `git status
  --ignored` showed nothing.

## A simulated working day

`evals/day/simulate.py`

The benchmark's agents work about a minute each; testers' sessions will last hours, with many edits
to the same files. This drives the server (on a fake clock, no model) through scripted days: three
people, 9:00 to 17:00 with a lunch hour, tasks of 30–120 minutes in one package of a 36-module
repository, an edit every 2–6 minutes, each checked first, a new agent session per task. *Overlap* is
how often a new task goes to a package a teammate is in at that moment. Counted per person-hour:
what an agent is shown (warnings before an edit; notifications after one), alarms (medium or high),
**repeats** (shown to the same session about the same file and teammates again), **stale** (about
teammate activity over an hour old) and warnings where a teammate changed **the same function** in
the last hour, at their first showing in a session.

**What it found.** Almost every warning an agent was shown was a repeat: before each edit to a file
a teammate had touched, the same text again. The benchmark could not see this: it counts the
server's warning records, one per session, file and cause per 15 minutes, while the agent was shown
the warning at every edit. Two changes:
- A warning a session was just shown is **not shown again until something changes**: a new teammate,
  a higher severity, or (for medium and high) what the teammate did. A serious warning is repeated
  once per dedupe window (15 minutes) while it lasts; a low one ("edited other parts of the file")
  once per session. An agent that asks (`check_conflicts`, `ensemble check`) always gets everything,
  and a refusal always shows.
- A teammate's change to **other functions** of a file you edited is a low notice, as the check
  before an edit already rated it: git merges those. The same function stays high; unknown, medium.

5 simulated days per overlap level, same seeds before and after
([`evals/day/results/day.md`](../evals/day/results/day.md)):

| Per person-hour, 50% overlap | Before | After |
|---|---:|---:|
| Warnings shown before an edit | 4.2 | 1.4 |
| Repeats among them | 3.6 | 0.5 |
| Alarms (medium or high) | 1.8 | 0.8 |
| Same function, first showing in a session (count over 5 days) | 21 | 21 |

At 20% overlap, warnings shown fell from 1.7 to 0.5 per person-hour; with no overlap, Ensemble showed
0.2 (a teammate's earlier task in the same package) before and after. No same-function warning was
lost. Two notifications counted as "same function" before became low: each reported a teammate edit
to other functions, and the same teammate's edit to the same function had been flagged before the edit.

**With real agents** (the benchmark's Ensemble arm, runs 1–2 of every scenario, before and after):
warnings shown before an edit fell from 107 to 44, with every run correct both times
([False alarms](#false-alarms)).

**Limits.** Scripted work, not agents: nobody reacts to a warning, so this measures what is shown,
not what it changes. The rates depend on the made-up repository and task sizes; the ratio before and
after is the result, not the absolute numbers.

## Robustness

`tests/robustness/` puts each part where real setups break it, with a time or size budget where it
matters. All of it runs in `make test`; the 100,000-file repository and the Postgres upgrades run in
their own CI jobs. Measured on one Mac (Apple silicon), Python 3.11, December 2026.

**The server failing.** A proxy in front of a real server fails on command: refused, reset, hanging,
dripping a byte every half second, 500/503, bytes that aren't HTTP, an HTML login page, a 50 MB answer,
a body that stops halfway. Every hook exits 0 and shows the agent nothing (fail-open; with
`ENSEMBLE_FAIL_MODE=closed` edits are blocked under every "server down" case).

| Failure | Before | Now |
|---|---|---|
| refused, reset, 500, 503, not HTTP, HTML | 0 s | 0 s |
| hanging, or a body that stops halfway | each hook waited its full timeout (2.5–5 s), on every tool call all session | one hook waits; for 30 s after, hooks skip the server (0 s) |
| a byte every half second | each hook was held as long as the server kept dripping (60 s in the test, killed at 5 min) | same as hanging: urllib's timeout is per read, so requests now have an overall deadline |
| a 50 MB answer | read whole into memory by every hook | at most 16 MB read (1 GB for `export`) |
| an error message quoting the server's bytes | its terminal escapes reached the terminal | control characters stripped, as from any answer |
| a 200 that isn't JSON (captive portal) | a raw `ValueError` in the CLI | "answered with something that isn't Ensemble's JSON" |

Only failures that cost time open the 30 s window: a refused connection doesn't, so a restarted server
is used at once, and any success closes it.

**The git remote failing.** `land` against a hanging remote waited 120 s for `git fetch`, then died with
a Python traceback; now git gives up on a transfer that stalls for 30 s (`GIT_HTTP_LOW_SPEED_*`, ssh
`ServerAliveInterval`) and `land` says the remote didn't answer. Background syncs never prompt (ssh
`BatchMode`); `land` still may, for a key's passphrase. A user's own `core.sshCommand`,
`GIT_SSH_COMMAND` or `GIT_SSH` is no longer overridden: before, git sync replaced it, so a custom key
or wrapper silently stopped working for git sync and the landing turn.

**Clocks.** A team server uses only its own clock. Git sync judged a teammate's snapshot stale by the
time inside it, their clock against yours: a teammate whose clock ran 15 minutes behind vanished from
your view. Now a snapshot that arrived since a fetch less than 15 minutes ago is fresh whatever its time
says, and that arrival measures the clock difference, which is used when you've been offline. Replays
are told by a sequence number in each signed snapshot, not its time, so a clock set back (an NTP
correction) no longer makes a teammate's new work look like a replay. The landing turn still compares
an expiry time written by one machine with another's clock: a clock many minutes fast can take a live
turn. Git still refuses the overlapping push and `land` rebases and retries, and the first holder can
no longer free the new turn; `test_clock_skew.py` covers it.

**Upgrades.** A database at each of the 10 earlier schema versions, with rows in every table, upgrades
to the current one with every row kept, no broken foreign key, every row readable (a whole-project
export) and the team able to carry on. On Postgres (support began at v9), a database upgraded step by
step has exactly the tables and columns of a new one.

**Hostile API input.** About 12,700 requests over all 50 operations, as admin, member, nobody and a
forged token: wrong types, nesting 100,000 deep, 100 KB and invisible strings, path ids that aren't ids.
No 500 and the server stays healthy. It found one: a lone surrogate (valid JSON, not encodable) made
the 422 answer itself fail, because FastAPI quoted every invalid value back. Validation errors now name
the field and the problem without quoting the input.

**Size and time.**

| | Measured | Budget in the tests |
|---|---|---|
| A hook in a 105,000-file repository (process start included) | 67–87 ms, the same as in a small one | median 0.5 s |
| The daemon's `git status` scan there | 0.12 s; scans now space out to stay under 10% of a core | 2 s |
| Server calls a hook makes, after a teammate's 20,000 edits | 4.9 ms (4.1 ms at the start); database 0.8 MB | 3× the start |
| One daemon per worktree, 10 worktrees | 34 MB and 0.4% of a core each, idle | not tested (measured once) |

Unbounded growth found and capped: undelivered notes in the daemon (now 2,000; a hook shows 20) and
`hook.log` with `ENSEMBLE_DEBUG=1` (now 2 MB plus one older file). The ledger, outbox and daemon log
were capped already.

Not covered: a Windows machine (CI only), networks that corrupt data rather than drop it, a disk that
fills up, and a real team's week, which is the pilot's job.

## Reproducing

```bash
make eval                                                         # both, default sizes
.venv/bin/python scripts/eval_merge_prediction.py --scenarios 200 --seed 7 --show-misses
.venv/bin/python scripts/eval_live.py --runs 30 --rtt 60
.venv/bin/python scripts/eval_codeintel.py --show                 # code intelligence per language
.venv/bin/python -m pytest tests/robustness -q                    # robustness (ENSEMBLE_TEST_BIG=1: 100k files)
.venv/bin/python evals/scenarios/alarms.py label --root <sweep> --arm ensemble --max-run 2 --out labels.jsonl
.venv/bin/python evals/scenarios/alarms.py sample --labels labels.jsonl -n 40  # alarms to check by hand
```
