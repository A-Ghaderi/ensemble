---
name: land
description: Land committed work with Ensemble's coordinated landing - wait for the team's landing turn, rebase on the latest main, run the team's tests, and push, one teammate at a time. Use when the user asks to land, ship, merge or push finished, committed work in a repository that uses Ensemble.
---

# Land committed work

1. Make sure the work is committed (`git status`). If there are uncommitted changes, ask the user whether
   to commit them first.
2. Run `ensemble land` with a long timeout (10 minutes): it waits while a teammate lands, rebases,
   runs the team's test command and pushes.
3. If it stops, it says why and what to do (resolve a conflict, fix a failing test, wait for an
   approval). Do that, then run `ensemble land` again. Never push around it with `git push --force`.

Tell the user what landed (the commit it reports) or what is blocking it.
