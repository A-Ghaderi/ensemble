---
name: demo
description: Show what Ensemble does with a pretend teammate - a fake teammate starts editing a file in this repository and the agent gets the warning a real teammate's work would produce. Use when the user wants to see or try Ensemble, or check that it works.
---

# See Ensemble work

Run `ensemble demo`. It adds a pretend teammate on this machine who starts changing a function in
this repository, and prints what happens. Then try editing that same function: the edit check shows you
the teammate's work before you change it. Explain to the user what they saw: that is the warning every
agent on their team gets before it edits a teammate's work in progress.

Run `ensemble demo --stop` afterwards if the output says so, to remove the pretend teammate.

`ensemble demo` needs Ensemble set up in this repository on this machine; if it isn't, run
the setup skill (`/ensemble-agents:setup` in Claude Code) first.
