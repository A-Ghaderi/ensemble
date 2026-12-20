# Usability test: can a developer get value from Ensemble in 15 minutes?

The [newcomer trial](NEWCOMER_TRIAL.md) showed that AI agents can set Ensemble up from the docs.
It can't show whether *people* find it worth keeping. This page is a script for a one-hour session
with 3 to 5 developers who already use a coding agent. Five people find most of the problems that
a design has (Nielsen); run it again after fixing what they find.

## Who to recruit

- Developers who use Claude Code, Codex CLI, Gemini CLI or Cursor at least weekly.
- At least one who has never heard of Ensemble, and one who works in a team of 3 or more.
- Mixed setups: macOS and Linux; with and without `uv`/`pipx`.

Pair people up for task 3 (two people on one repository, each on their own machine), or let one
person run two checkouts.

## Setup (moderator, before the session)

- A small repository the participant may change, pushed somewhere both people can clone.
- A clean machine or user account: no Ensemble installed, no `~/.config/ensemble`.
- A screen recording and a timer.
- Give the participant only the README link. Don't explain Ensemble first.

## Tasks

Read each task aloud, then stay quiet. Ask the participant to think aloud. Help only after 5
minutes stuck, and note the moment.

| # | Task (what you say) | Done when | Record |
|---|---|---|---|
| 1 | "Install Ensemble and set it up in this repository." | `ensemble doctor` passes | time; every command typed; errors |
| 1b | "Show yourself what Ensemble does, without a teammate." | they ran `ensemble demo` and can say what the warning meant | did they find the demo? did the warning make sense? |
| 2 | "Run two agents on this repo at once, in two checkouts. Ask both to change the same function." | an agent shows the other's work before editing, or a warning appears | time to the first warning; did they notice it? |
| 3 | (pair) "Your teammate wants to join. Get them in." (run it once with a team server, once with `--git-sync`) | the teammate's `doctor` passes on the same project | time; how the join line travelled (chat, email, README) |
| 4 | "Split *add CSV export* between the two of you so you don't collide." | `ensemble plan` output accepted, or the participant's own split | did they find `ensemble plan`? did they trust the split? |
| 5 | "Something's off: the agents stopped seeing each other. Fix it." (moderator stops the server or deletes `.mcp.json`) | `doctor` passes again | time; did they reach for `doctor` or `up`? |

## Measures

- **Time to first coordination**: from the start of task 1 to the first warning or briefing an agent
  shows in task 2. Target: under 15 minutes.
- **Task success**: done without help / done with help / not done.
- **Moments of doubt**: each point where the participant guessed, re-read or asked. Write the exact words.
- **Unprompted value**: did the participant say what Ensemble saved them, without being asked?

## After the tasks (10 minutes)

Score each from 1 (strongly disagree) to 5 (strongly agree):

1. I would keep Ensemble running on my next team project.
2. Setting it up took less effort than I expected.
3. The warnings told me something I didn't already know.
4. The warnings interrupted my agent more than they helped.
5. I understood what Ensemble sends to the server.
6. I'd be comfortable asking my team to install it.

Then ask:

- "What almost made you give up?"
- "What would you tell a colleague Ensemble does, in one sentence?"
- "Which command or message confused you?"
- "Would your company allow this? What would they need to see first?"

## Writing it up

For each participant, one table row: setup, task results and times, scores, and the three biggest
problems in their own words. Keep names, repository names and join codes out of the write-up. Then
list the problems by how many people hit them, fix the top ones, and record what changed in
`CHANGELOG.md`. Re-run with new people; people who have done it once can't tell you whether setup is easy.
