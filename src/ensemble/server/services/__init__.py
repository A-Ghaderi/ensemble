"""Business logic, framework-free so it can be driven by HTTP, tests or any future transport.

:class:`Ensemble` is the composition root: it wires one service per area of the product over a
shared :class:`~.context.ServiceContext`. Every mutating call appends to the event log (the
dashboard's live feed) and, where other people's work is affected, queues targeted notifications
that hooks inject into their agents.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from ..github import GitHubGateway
from ..github_users import GitHubUsers
from ..semantic import Judge, lexical_judge
from ..storage import Database, Store
from .activity import ActivityService
from .alerts import AlertService, Poster, post_json
from .claims import ClaimService
from .context import Clock, Runner, Scheduler, ServiceContext
from .decisions import DecisionService
from .feedback import FeedbackService
from .github import GitHubService
from .intents import IntentService
from .noise import NoiseService
from .notifications import NotificationService
from .privacy import PrivacyService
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
        github_users: GitHubUsers | None = None,
        post: Poster | None = None,
        background: Runner | None = None,
        later: Scheduler | None = None,
    ) -> None:
        self.db = db
        self.clock = clock
        self.store = Store(db)
        run = background or _thread_pool()
        ctx = ServiceContext(
            store=self.store, clock=clock, judge=judge or lexical_judge, background=run, later=later or _timer(run)
        )
        self.notifications = NotificationService(ctx)
        self.alerts = AlertService(ctx, post or post_json)
        self.notifications.on_notify = self.alerts.consider
        self.noise = NoiseService(ctx)
        self.notifications.wanted = self.noise.wanted
        self.projects = ProjectService(ctx, github_users)
        self.sessions = SessionService(ctx)
        self.claims = ClaimService(ctx, self.notifications)
        self.intents = IntentService(ctx, self.claims, self.notifications)
        self.workspaces = WorkspaceService(ctx, self.notifications)
        self.feedback = FeedbackService(ctx, self.noise.quiet_kinds)
        self.activity = ActivityService(
            ctx,
            self.notifications,
            self.workspaces,
            self.intents.track_edit,
            warnings=self.feedback.record_warning,
            noise=self.noise.filter_conflicts,
        )
        self.decisions = DecisionService(ctx, self.notifications)
        self.privacy = PrivacyService(ctx)
        self.views = ViewService(ctx, self.projects, self.sessions, self.notifications, prune=self.privacy.maybe_prune)
        self.github = GitHubService(ctx, self.workspaces, github)


def _timer(run: Runner) -> Scheduler:
    """Hand a task to *run* after a delay, on a daemon timer thread."""

    def later(delay: float, task: Callable[[], None]) -> None:
        timer = threading.Timer(max(0.0, delay), run, args=(task,))
        timer.daemon = True
        timer.start()

    return later


def _thread_pool() -> Runner:
    """Background work (model judges) on two threads; a failed task is logged, never raised."""
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ensemble-bg")
    log = logging.getLogger("ensemble.server")

    def run(task: Callable[[], None]) -> None:
        def guarded() -> None:
            try:
                task()
            except Exception:
                log.exception("background task failed")

        pool.submit(guarded)

    return run


__all__ = ["Ensemble"]
