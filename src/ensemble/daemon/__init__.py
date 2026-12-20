"""The local daemon: one background process per checkout that keeps team state live (stdlib only).

Hooks fire only when an agent acts, so on their own they learn about teammates late and pay a network
round trip each time. The daemon fixes both: it holds the server's inbox stream open (updates arrive
the moment they are created), answers hooks from memory over a Unix socket, notices edits made outside
hooked agents, and keeps the server's picture of this checkout's unmerged work current for merge
prediction. See docs/ARCHITECTURE.md ("Live mode").

Only :mod:`.runtime`, :mod:`.protocol` and :mod:`.control` are imported on the hooks' hot path; the
daemon's own modules load only in the daemon process.
"""
