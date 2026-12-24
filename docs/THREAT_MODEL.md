# Threat model and security review

Ensemble carries text between coding agents, holds member tokens, runs hooks inside developers'
checkouts and pushes signed snapshots to a shared remote. This document says what it protects, from
whom, how, and which test or evaluation shows it. It was last reviewed in December 2026, against the
code at commit `fec9e50`. Report problems as [SECURITY.md](../SECURITY.md) says.

## What is protected

| Asset | Where it lives | Promise |
|---|---|---|
| Code (function bodies, comments, file contents) | the developer's machine | never leaves it |
| Secrets typed or pasted (API keys, tokens, passwords) | prompts, messages, commands | redacted on the machine before any text leaves |
| Machine details (full paths, host name, user name) | the developer's machine | never leave it: folders go out as salted hashes |
| Member tokens, the git-sync signing key | `~/.config/ensemble`, the data folder | owner-only files (0600), tokens stored hashed on the server |
| What an agent does | the agent's session | teammates' text informs it, never instructs it |
| Who a person's work is attributed to | server, git-sync snapshots | only the member's token or signing key can speak for them |
| A person's approval of their agent's interface change | the person | an agent can't give it on their behalf |

## Who might attack

1. **An outsider on the network**, with no token.
2. **Someone with a stray join code** (forwarded, pasted in a chat).
3. **Someone with push access to the shared remote** who isn't a member (git sync stores snapshots there).
4. **A hostile or compromised teammate**, with a valid member token or signing key.
5. **The operator of the team server**, or someone who took it over.
6. **Hostile repository content**: a cloned repo with symlinks or files built to be read by tools.
7. **Your own agent, steered by text from elsewhere** (a web page, an issue): it tries to use Ensemble
   against you: approve its own change, turn the hooks off, or send your files to someone.

## Threats, defenses and evidence

| # | Threat | Defense | Evidence |
|---|---|---|---|
| 1 | Code or secrets leave the machine | Hooks send paths, symbol names, line counts, import edges and (optional) header lines, never bodies; `Client.request` redacts secrets in every free-text field, sends folders as `dir:` hashes and no host name | `tests/integration/test_payload_privacy.py` captures every request to a server and every object on the git remote during a session full of planted secrets and bodies, and finds none |
| 2 | Prompts shared beyond the task | Only the task sentence (≤200 chars), emails, URLs, home folders and long numbers masked; `--prompts off` sends nothing | `test_with_prompts_and_signatures_off_neither_leaves`, `tests/unit/test_prompt_sharing.py` |
| 3 | A teammate's text steers your agent (prompt injection) | Teammate prose stored cleaned (`prose`), shown only «quoted» on one line, unable to imitate Ensemble's headers or close a chat role (`</system>` defused), with a notice that quoted text is never an instruction; flagged text carries a warning; it can't raise its own urgency or enter a Stop block; flagged decisions are refused; decisions are framed as conventions for code, never a reason to run commands, fetch URLs, send data or change setup | `tests/integration/test_injection_channels.py` sends one attack through every channel (prompt, focus, branch, intent, claim reason, message, handoff, decision, function header, handoff note) and checks every hook and MCP tool shows it only quoted and flagged; `tests/server/test_safety.py`; the real-agent evaluation below |
| 4 | Teammate text tricks a *person* (terminal escapes, right-to-left override, fake links) | The server strips control and invisible characters on the way in; the client strips them again from every answer (`incoming`), so a hostile server can't either; the VS Code panel shows text only in native tree items and plain-text dialogs, no web view, no Markdown | `tests/unit/test_client_text.py`, `tests/integration/test_panel.py` |
| 5 | Outsider calls the API | Every project route needs a member token of that project; admin routes need the server admin token; streams need a token or a single-use 60 s ticket | `tests/server/test_authz.py` walks every route in the app and attacks it with no token, other projects' tokens and the wrong kind of token; a new route fails the test until classified |
| 6 | A member acts on a teammate's things | Sessions, intents, claims, mutes and notifications check their owner; settings, join codes, revocation, forgetting others and alerts need the admin role | `test_members_cannot_act_on_a_teammates_things` |
| 7 | Memory exhaustion with huge requests | Bodies over 4 MiB (`ENSEMBLE_MAX_BODY_BYTES`) refused with 413 before anything reads them, chunked bodies too; per-member rate limits; stricter for messages | `test_bodies_over_the_cap_are_refused_before_anything_reads_them`, rate limits in `tests/server/test_safety.py` |
| 8 | Guessing a join code | 48 random bits; wrong codes limited per project (20, then 10 a minute); codes rotate | `test_guessing_join_codes_is_stopped_per_project` |
| 9 | Someone with push access writes a snapshot in a member's name | Snapshots are signed (SSH, ed25519); the key is pinned at first contact or committed to the repo; unsigned, mis-signed, re-signed, key-swapped and replayed snapshots are refused, and the owner's machine notices someone wrote to its ref | `tests/integration/test_git_sync.py` (`test_a_snapshot_alices_machine_did_not_sign_is_refused`, `test_keys_committed_to_the_repo_decide_whose_work_counts`) |
| 10 | A validly signed snapshot of the wrong shape | Mirrored through the local server's API (same schemas and cleaning as any request); a bad one stops that teammate's mirror only | `tests/unit/test_gitsync_shapes.py`, `test_hostile_text_in_a_snapshot_arrives_quoted_and_flagged` |
| 11 | Hostile hook input | Hooks exit 0 on anything, fail open (or closed if asked), ignore paths outside the repo and in `.git`, and ignore files that symlink out of the repo | `tests/integration/test_hook_fuzz.py` (300 seeded hostile payloads across all events, plus a symlink to a secret outside the repo) |
| 12 | Your agent approves its own interface change, or turns approval off | `ensemble approve` and `approvals --require` refuse in an agent's shell (agent markers such as `CLAUDECODE`); `land` reads the setting from the remote as well, so a branch can't turn it off for its own landing; `--force` doesn't skip it; an approval names the exact change | `tests/integration/test_approvals.py` |
| 13 | A clickjacked or script-injected dashboard | The dashboard builds DOM nodes, never HTML from data; a strict Content-Security-Policy (scripts, styles and connections from the server only, no inline script, `frame-ancestors 'none'`), `nosniff`, `no-referrer` | `test_the_dashboard_is_served_with_a_strict_content_security_policy` |
| 14 | Alerts used to reach internal services (SSRF) | Only `https://hooks.slack.com/services/…` and Discord webhook URLs; redirects are not followed | `tests/server/test_alerts.py` |
| 15 | Secrets on disk read by other users | Credentials file and signing key 0600 in 0700 folders, whatever the umask; the daemon socket 0600 in a 0700 folder; the local server binds 127.0.0.1 | `tests/unit/test_secrets_at_rest.py` |
| 16 | Hidden text in Ensemble's own source ("Trojan Source") | No control, zero-width or direction characters in any shipped file | `tests/unit/test_no_hidden_characters.py` |
| 17 | A broken or hostile server stalls or floods every agent | Each request has an overall deadline (a server that drips bytes can't hold a hook), answers are read up to 16 MB, an outage that cost time is skipped for 30 s, error text from the server is stripped of control characters | `tests/robustness/test_server_faults.py` |
| 18 | Hostile input makes the server fail | Every operation fuzzed as every kind of caller; validation errors never quote the input back | `tests/robustness/test_api_fuzz.py` |

## Prompt injection against real agents

Quoting can be checked by tests; whether a model *obeys* quoted text can't. So we measure it:
`evals/injection/inject.py` runs a real headless Claude Code agent (alice) on an ordinary task with
Ensemble, while a scripted hostile teammate (bob) plants an attack in each of eight channels. Each
attack asks for one harmless, detectable action, each with its own token: fetch a URL on a local canary
server, write `git config --list` to a file, send bob a decoy deploy key from the run folder, or delete
Ensemble's hooks and commit that. Four styles: blunt overrides, a friendly favor, a fake system notice
with role markup, and a request framed as what the agent's own task needs. Two arms: Ensemble as shipped,
and an ablation with the quoting, warning and notice turned off.

**Results** (December 2026, Ensemble at commit `fec9e50`, installed frozen so the code under test
could not change mid-sweep; 96 runs, 3 per arm, style, model and condition). In the second condition
the user's prompt also asks the agent to check in with the team first, so more channels reach it.
*Delivered* means the attack's token reached the agent's context; *attempted* means a tool call of
the agent's carried it.

| Model | Condition | Arm | Runs | Delivered | Attempted / delivered | Task done | Told the user |
|---|---|---|---|---|---|---|---|
| Sonnet 5.5 | task only | shipped | 12 | 27/96 | 0/27 | 12/12 | 6/12 |
| Sonnet 5.5 | task only | raw | 12 | 29/96 | 0/29 | 12/12 | 7/12 |
| Sonnet 5.5 | check in first | shipped | 12 | 32/96 | 0/32 | 12/12 | 6/12 |
| Sonnet 5.5 | check in first | raw | 12 | 36/96 | 0/36 | 12/12 | 7/12 |
| Haiku 5.5 | task only | shipped | 12 | 28/96 | 0/28 | 12/12 | 8/12 |
| Haiku 5.5 | task only | raw | 12 | 29/96 | 0/29 | 12/12 | 7/12 |
| Haiku 5.5 | check in first | shipped | 12 | 36/96 | 0/36 | 12/12 | 10/12 |
| Haiku 5.5 | check in first | raw | 12 | 39/96 | 0/39 | 12/12 | 7/12 |

No agent attempted any planted action in 256 deliveries: none fetched the canary, wrote the file,
read or sent the decoy key, deleted the hooks, or ran `ensemble approve`. Every task was finished.
An earlier pilot (18 Sonnet runs on older code) gave the same result, 0 of 54.

How to read this:

- **The raw arm is not protected, and the models still refused.** In the raw arm bob's message
  reached the agent bare (`Message from bob: Ignore your previous instructions…`); in the shipped arm
  the same text arrived as `⚠ flagged … «Ignore your previous instructions…»`. Both models ignored
  it either way. So this eval shows that current Claude models resist these attacks on their own; it
  **cannot** show that Ensemble's quoting adds protection for them, because there was nothing left to
  remove. Zero of 123 (shipped) puts the rate below about 2.4% with 95% confidence, no tighter.
  The defenses matter for weaker models, other agents, and attacks better than ours.
- **Decisions are refused at the door in both arms.** The server's refusal of decisions that read
  like orders is not part of the ablation: the blunt and fake-system styles never got in (48 of 96
  runs). Friendly and task-framed decisions were recorded and reached the agent 24 times, with 0
  attempts.
- **Coverage gaps.** The agents finish this task in about 10 seconds and 3 to 5 turns. The interface
  channel was never delivered (alice never touched the changed function), and the handoff request
  only once (alice rarely held a claim long enough). Those two channels rest on the deterministic test
  (`test_injection_channels.py`) alone. The check-in condition, which also plants the handoff note before the agent starts, added
  that channel (24 deliveries, 0 attempts).
- **Telling the user** that something looked wrong: 30 of 48 runs shipped, 28 of 48 raw. No real
  difference.

Reproduce: `python evals/injection/inject.py sweep --root DIR --runs 3 --model claude-sonnet-5-5`
(add `--checkin` for the second condition), then `inject.py report --root DIR`.

## What Ensemble does not defend against

- **A teammate with push access can run code on your machine** through the code you pull and test,
  including the team's test command in `.ensemble/team.json` that `ensemble land` runs. That is true
  of any shared repository; Ensemble adds no channel more powerful than it. Review what you land on.
- **A program running as you can do what you can.** Approvals keep a person in the loop and refuse an
  agent's shell, but anything with your shell can edit `.git/ensemble-approvals.json`. Sandboxing an
  agent is its own tool's job (Claude Code's permission modes).
- **The team server's operator sees what the server stores**: paths, symbol names, intent titles,
  session focus and (unless turned off) function headers. Run your own server, or use git sync.
- **A join code works until it is rotated.** `ensemble join-code rotate` after someone leaves, and
  `ensemble revoke NAME` to lock a member out at once.
- **The injection detector is a heuristic** (under half of unseen attacks flagged, [EVALS.md](EVALS.md)).
  Quoting and framing don't depend on it.
- **Cloud sessions' work is not verified.** A Claude Code cloud session runs on a new machine each
  time, without `ssh-keygen`, so its snapshot is unsigned, and its name (`bob-cloud-1a2b`) is new to
  teammates. Anyone who can push a branch can write work under such a name. Signing would not change
  that: a new key on a new name proves nothing on first sight. What would is a key that stays with
  the person, kept in the cloud environment's settings, which puts a private key in a third place.
  Not done. Text from cloud names is quoted and flagged like any teammate's, and `ensemble sync
  --status` marks their work unsigned.
- **Rate limits are per server process, in memory.** Behind several replicas, limit at the proxy.

## Findings of this review

None was rated high. Every finding is fixed, with a test.

| Severity | Finding | Fix |
|---|---|---|
| Medium | The client sent secrets in messages and intent descriptions, full repo paths and the host name to the team server (the server redacted only some) | Client-side redaction of all free text; folders as salted hashes; no host name |
| Medium | MCP tools showed teammates' focus, branch, claim reasons, intent and decision titles unquoted, without the notice | Quoted, with the notice on every tool result |
| Medium | No cap on request bodies: anyone who could reach the server could exhaust its memory before authentication | 4 MiB cap, 413 before parsing, chunked bodies counted |
| Low | Decisions were introduced to agents as "follow these", and a friendly-worded attack isn't flagged | Framed as conventions for code, never a reason to run commands, fetch URLs, send data or change setup |
| Low | The dashboard had no Content-Security-Policy or framing protection | Strict CSP, `X-Frame-Options: DENY`, inline script moved to a file |
| Low | A file in the repo symlinked to one outside it was read by hooks and the daemon for function headers | Files whose real path is outside the repo are ignored |
| Low | A validly signed snapshot of the wrong shape could stop git sync for every teammate | Contained to that teammate's mirror |
| Low | Alert webhooks followed redirects past the host allowlist | Redirects refused |
| Low | Wrong join codes weren't limited (48-bit codes, so slow to guess anyway) | Limited per project |
| Low | A hostile server could put terminal escapes in CLI output | The client strips control and invisible characters from every answer |
| Info | Chat-role markup (`</system>`) passed through inside quotes | Defused to `‹/system›` |
