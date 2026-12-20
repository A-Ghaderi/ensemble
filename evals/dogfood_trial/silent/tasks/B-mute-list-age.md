# `ensemble mute --list` should say when each mute was made

`ensemble mute --list` shows each mute and when it ends. People forget why they muted something; seeing
when they did it helps. Show it on each line, like `muted 2h ago`, next to the end time.

The server knows when each mute was made but doesn't return it yet: include it (`created_at`) in what
the mutes endpoint returns. For the text, use the helper the other commands already use for "N
minutes ago", so every command words times the same way.

Done when `ensemble mute --list` shows `muted 2h ago` for a mute made two hours ago, and there are tests.
The command is in `src/ensemble/cli/commands/noise.py`.
