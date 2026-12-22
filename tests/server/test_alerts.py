"""Team alerts in Slack and Discord."""

from __future__ import annotations

import pytest

from ensemble.server.errors import InvalidInput, PermissionDenied
from ensemble.server.services import Ensemble
from ensemble.server.services.alerts import mask, payload, valid_url
from support.team import Team

SLACK = "https://hooks.slack.com/services/T000/B000/abcdefgh1234"
DISCORD = "https://discord.com/api/webhooks/123/token-wxyz"


@pytest.fixture
def posted():
    return []


@pytest.fixture
def t(db, clock, posted):
    svc = Ensemble(db, clock=clock, background=lambda task: task(), post=lambda url, body: posted.append((url, body)))
    return Team(svc)


@pytest.mark.parametrize(
    ("channel", "url", "ok"),
    [
        ("slack", SLACK, True),
        ("discord", DISCORD, True),
        ("slack", "http://hooks.slack.com/services/x", False),  # not https
        ("slack", "https://hooks.slack.com.evil.example/services/x", False),
        ("slack", "https://hooks.slack.com/other/x", False),
        ("discord", "https://169.254.169.254/api/webhooks/x", False),  # the server never calls anything else
        ("discord", SLACK, False),
    ],
)
def test_only_the_channels_own_webhook_urls(channel, url, ok):
    assert valid_url(channel, url) is ok


def test_admins_configure_and_see_only_a_masked_url(t):
    with pytest.raises(PermissionDenied):
        t.svc.alerts.configure(t.m("sara"), "slack", SLACK)
    with pytest.raises(InvalidInput, match=r"https://hooks\.slack\.com/services/"):
        t.svc.alerts.configure(t.m("aref"), "slack", "https://example.com/x")
    config = t.svc.alerts.configure(t.m("aref"), "slack", SLACK, "medium")
    assert config["url"] == "https://hooks.slack.com/services/…1234"
    assert "abcdefgh" not in str(t.svc.alerts.list(t.m("aref")))
    assert mask(DISCORD) == "https://discord.com/api/webhooks/…wxyz"


def test_an_overlap_told_to_both_sides_is_posted_once(t, posted):
    t.svc.alerts.configure(t.m("aref"), "slack", SLACK)
    t.svc.intents.declare(t.m("sara"), title="VAT", scope=["billing/**"], session_id=t.s("sara"))
    t.svc.claims.create(t.m("mike"), patterns=["billing/tax.py"], mode="exclusive", session_id=t.s("mike"))
    t.svc.activity.check(t.m("sara"), "billing/tax.py", session_id=t.s("sara"))
    for name in ("mike", "sara"):
        t.svc.notifications.notify(
            t.pid,
            member_id=t.m(name)["id"],
            kind="merge_risk",
            severity="high",
            title=f"Merge conflict predicted ({name}'s view)",
            body="Both change compute_tax",
            ref={"path": "billing/tax.py", "overlaps": ["ws1", "ws2"]},
        )
    risks = [body for _, body in posted if "Merge conflict predicted" in body["text"]]
    assert len(risks) == 1
    assert all(url == SLACK for url, _ in posted)


def test_messages_and_minor_news_stay_out_of_the_channel(t, posted):
    t.svc.alerts.configure(t.m("aref"), "discord", DISCORD)
    t.svc.notifications.send_message(t.m("sara"), "mike", "secret plans")
    t.svc.notifications.notify(
        t.pid, member_id=t.m("mike")["id"], kind="edit_impact", severity="medium", title="minor", ref={}
    )
    assert posted == []


def test_teammates_text_cannot_ping_or_link():
    slack = payload("slack", "shop", "high", "<!channel> look <http://x|here>", "body & <@U1>", "sara")
    assert "<!channel>" not in slack["text"]
    assert "&lt;!channel&gt;" in slack["text"]
    discord = payload("discord", "shop", "high", "@everyone [click](http://x)", "@here", "sara")
    assert "@everyone" not in discord["content"].replace("@\u200beveryone", "")
    assert "](" not in discord["content"]
    assert discord["allowed_mentions"] == {"parse": []}


def test_removing_a_channel_stops_it(t, posted):
    t.svc.alerts.configure(t.m("aref"), "slack", SLACK)
    assert t.svc.alerts.remove(t.m("aref"), "slack")
    t.svc.notifications.notify(
        t.pid, member_id=t.m("mike")["id"], kind="merge_risk", severity="block", title="x", ref={}
    )
    assert posted == []
    assert not t.svc.alerts.remove(t.m("aref"), "slack")


def test_a_test_message(t, posted):
    t.svc.alerts.configure(t.m("aref"), "discord", DISCORD)
    t.svc.alerts.test(t.m("aref"), "discord")
    ((url, body),) = posted
    assert url == DISCORD
    assert "Ensemble alerts work" in body["content"]


def test_an_alert_never_follows_a_redirect():
    import http.server
    import threading

    from ensemble.server.services import alerts

    hits: list[tuple[str, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            hits.append(("POST", self.path))
            self.send_response(302)
            self.send_header("Location", "/internal-admin")
            self.end_headers()

        def do_GET(self) -> None:
            hits.append(("GET", self.path))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        alerts.post_json(f"http://127.0.0.1:{server.server_address[1]}/services/x", {"text": "hi"})
    finally:
        server.shutdown()
    assert hits == [("POST", "/services/x")]
