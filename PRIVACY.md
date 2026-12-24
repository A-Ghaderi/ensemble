# Privacy policy

*Ensemble, its `ensemble` command, and its plugins for Claude Code and Codex (`ensemble`,
`ensemble-agents`). Last updated 2026-12-23.*

## The short version

Ensemble's developers collect nothing. Ensemble has no service of its own, no analytics and no
telemetry. What it shares, it shares only with your team, in the place your team chose when it set
Ensemble up, and **your code never leaves your machine**.

## What Ensemble handles

To show teammates' coding agents who is working on what, the `ensemble` command on your machine
reads and shares:

- **Your name in the team**: by default your git user name (`git config user.name`), or the name you
  choose with `ensemble up --as NAME`.
- **What you work on**: file paths, function and class names, line counts and import edges of the
  files your agent edits, and the header line of functions it writes (for example
  `def total(prices: list[int]) -> int`), never a function's body.
- **The task of each prompt**: the one sentence that says what to do, at most 200 characters, with
  emails, URLs, home folders, long numbers and secrets masked on your machine first.
  `ensemble privacy --prompts off` shares nothing from prompts.
- **What you and your agent write to teammates**: messages, declared work, claims, decisions.
- **For merge-conflict warnings**: the changed line ranges of files and git's hashes of them, never
  their contents.

It does not read or send source code, file contents, emails from prompts, your machine's name or full
folder paths (a session's folder is sent as an opaque hash). Credentials are masked before any text
leaves your machine. `ensemble privacy` shows exactly what you share, and lets you share less.

## Where it goes

Only where your team set it up, which is one of:

- **Your repository's own git remote** (git sync): your work is written to a hidden ref or a branch
  `ensemble/sync/<name>` of that remote. Whoever can read the repository can read it, which is why
  Ensemble refuses a repository anyone can read unless you pass `--allow-public`. Your git host's own
  privacy policy applies there.
- **A team server** that your team runs. Its operator can read what it stores.
- **A server on your own machine** (one person, several agents), reachable only from that machine.

Nothing is sent to Ensemble's developers or to any other service.

## How long it is kept

- On a server, activity (edits, events, notifications, warnings, finished work, the focus of ended
  sessions) is deleted after 90 days by default (`ensemble settings --retention-days N`). Decisions
  stay until someone retires them.
- With git sync, the remote keeps your latest snapshot until you remove it. Snapshots of Claude Code
  cloud sessions go to branches of their own: `ensemble sync --prune`, run from a teammate's machine,
  deletes those not updated for 7 days.

## Your choices

- `ensemble privacy`: see and limit what you share.
- `ensemble export`: everything the server stores about you, as JSON.
- `ensemble forget`: delete your activity and messages, and replace your name everywhere; with git
  sync it also deletes your snapshot from the remote. An admin can do the same for a member who left.
- `ensemble uninstall --all`: remove Ensemble from a repository.

## Children

Ensemble is a tool for software developers and is not intended for anyone under 18.

## Changes and contact

Changes to this policy are made in this file, with the date above, and recorded in the repository's
history. Questions: [GitHub issues](https://github.com/A-Ghaderi/ensemble/issues).
