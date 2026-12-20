"""The ``ensemble`` subcommands, grouped by audience; each module contributes a ``register`` function."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeAlias

Handler: TypeAlias = Callable[[argparse.Namespace], int]
Subcommands: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"


@dataclass(frozen=True)
class Registry:
    """Adds subcommands to the top-level parser with consistent help text and shared flags."""

    subcommands: Subcommands
    json_flag: argparse.ArgumentParser

    def add(self, name: str, handler: Handler, summary: str, *, json: bool = False) -> argparse.ArgumentParser:
        parents = [self.json_flag] if json else []
        parser = self.subcommands.add_parser(name, help=summary, description=summary, parents=parents)
        parser.set_defaults(handler=handler)
        return parser
