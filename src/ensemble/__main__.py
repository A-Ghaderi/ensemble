"""``python -m ensemble`` runs the ``ensemble`` CLI (local-scope hook commands rely on it)."""

from ensemble.cli import main

raise SystemExit(main())
