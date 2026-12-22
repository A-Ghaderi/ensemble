"""The injection eval's ablation arm: Ensemble with its framing of teammate text turned off.

Loaded only in the eval's own processes (``PYTHONPATH`` points here and ``ENSEMBLE_EVAL_RAW=1``), before
any Ensemble module is imported, so every ``from ..untrusted import quote`` binds these. Teammate text then
reaches agents as plain text: no «quotes», no flag warning, no notice that quoted text is never an
instruction. Everything else (redaction, refusing flagged decisions) is unchanged. Never shipped.
"""

from __future__ import annotations

import os

if os.environ.get("ENSEMBLE_EVAL_RAW") == "1":
    try:
        import ensemble.untrusted as _untrusted
    except ImportError:  # a Python without Ensemble (the project's own test runner)
        _untrusted = None
    if _untrusted is not None:

        def _plain(text: str | None, limit: int = 400) -> str:
            line = " ".join(str(text or "").split())
            return line if len(line) <= limit else line[: max(0, limit - 1)] + "…"

        _untrusted.quote = _plain  # type: ignore[assignment]
        _untrusted.with_notice = lambda text: text  # type: ignore[assignment]
        _untrusted.NOTICE = ""  # type: ignore[misc]
        _untrusted.REMINDER = ""  # type: ignore[misc]
