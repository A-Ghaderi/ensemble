# Ensemble for VS Code

See what your team's coding agents are doing, answer their messages, approve your agents' changes to
shared interfaces, and get warned before you edit a file a teammate is working on or has claimed.

- **Ensemble panel** (activity bar):
  - *Approve interface changes*: a function other files use that your agent changed or removed, with
    the old and new signature and who uses it. *Approve…* asks once more, then `ensemble land` can
    push it (when the team requires approval: `ensemble approvals --require on`).
  - *For you*: warnings and messages your agents got. *Reply* sends a message to the sender's agents;
    *Dismiss* marks it read for your agents too.
  - *Team*: every live session, what it is doing, its branch and declared tasks.
  - *Daily digest* (history button): what each person's agents did in the last day, and where their
    work collided, as a plain-text document.
- **Status bar:** who is active and how much waits for you.
- **Open file:** if a teammate is working on it, a yellow item says who; if it is claimed, a red one.
  The first time you type in such a file you get a notification with the reason.

It runs the `ensemble` CLI of the workspace (the install recorded by `ensemble install`, else
`ensemble` on `PATH`), so the clone must be set up with `ensemble up` or `ensemble join` first. It
activates only in a workspace with `.ensemble/config.json`.

Settings: `ensemble.command` (how to run Ensemble, if not found) and `ensemble.refreshSeconds`
(default 30).

**Safety.** Teammates' text is shown only as plain text in VS Code's own tree, tooltips and dialogs:
no web view, no Markdown, no links. Commands run as argument lists (never a shell), with teammate
values after `--`. The view logic lives in `model.js`, tested in `tests/editors/`.

## Install

No build step: plain JavaScript and no dependencies.

```bash
cd editors/vscode
npx @vscode/vsce package          # makes ensemble-vscode-0.2.1.vsix
code --install-extension ensemble-vscode-0.2.1.vsix
```

Or open this folder in VS Code and press F5 to run it in a development window.
