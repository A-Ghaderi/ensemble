"""Business logic, framework-free so it can be driven by HTTP, tests or any future transport.

:class:`Ensemble` is the composition root: it wires one service per area of the product over a
shared :class:`~.context.ServiceContext`. Every mutating call appends to the event log (the
dashboard's live feed) and, where other people's work is affected, queues targeted notifications
that hooks inject into their agents.
"""

from __future__ import annotations

import time

from ..github import GitHubGateway
from ..semantic import Judge, lexical_judge
from ..storage import Database, Store
from .activity import ActivityService
from .claims import ClaimService
from .context import Clock, ServiceContext
from .decisions import DecisionService
from .github import GitHubService
from .intents import IntentService
from .notifications import NotificationService
from .projects import ProjectService
from .sessions import SessionService
from .views import ViewService
from .workspaces import WorkspaceService


class Ensemble:
    def __init__(
        self,
        db: Database,
        judge: Judge | None = None,
        clock: Clock = time.time,
        github: GitHubGateway | None = None,
    ) -> None:
        self.db = db
        self.clock = clock
        self.store = Store(db)
        ctx = ServiceContext(store=self.store, clock=clock, judge=judge or lexical_judge)
        self.notifications = NotificationService(ctx)
        self.projects = ProjectService(ctx)
        self.sessions = SessionService(ctx)
        self.claims = ClaimService(ctx, self.notifications)
        self.intents = IntentService(ctx, self.claims, self.notifications)
        self.workspaces = WorkspaceService(ctx, self.notifications)
        self.activity = ActivityService(ctx, self.notifications, self.workspaces)
        self.decisions = DecisionService(ctx, self.notifications)
        self.views = ViewService(ctx, self.projects, self.sessions, self.notifications)
        self.github = GitHubService(ctx, self.workspaces, github)


__all__ = ["Ensemble"]
