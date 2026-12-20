# Ensemble for VS Code

See who on your team, people and coding agents, is working where, and get warned before you edit a
file a teammate is working on or has claimed.

- **Status bar:** how many teammates are active and how much work is in progress. Click for the list
  of sessions, intents (declared and inferred) and exclusive claims.
- **Open file:** if a teammate is working on it, a yellow item says who; if it is claimed, a red one.
  The first time you type in such a file you get a notification with the reason.
- **Commands:** *Ensemble: Show Team*, *Ensemble: Open Dashboard*, *Ensemble: Refresh*.

It runs the `ensemble` CLI of the workspace (the install recorded by `ensemble install`, else
`ensemble` on `PATH`), so the clone must be set up with `ensemble up` or `ensemble join` first. It
activates only in a workspace with `.ensemble/config.json`.

Settings: `ensemble.command` (how to run Ensemble, if not found) and `ensemble.refreshSeconds`
(default 30).

## Install

No build step: plain JavaScript and no dependencies.

```bash
cd editors/vscode
npx @vscode/vsce package          # makes ensemble-vscode-0.1.0.vsix
code --install-extension ensemble-vscode-0.1.0.vsix
```

Or open this folder in VS Code and press F5 to run it in a development window.
