from __future__ import annotations

import pytest

from ensemble.client import github_device
from ensemble.client.errors import ApiError

CODE = github_device.DeviceCode("dev", "ABCD-1234", "https://github.com/login/device", 5, 60)


def poll(monkeypatch, answers):
    sleeps: list[float] = []
    replies = iter(answers)
    monkeypatch.setattr(github_device, "_post", lambda url, form: next(replies))
    now = [0.0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    return sleeps, lambda: github_device.wait_for_token("https://github.com", "cid", CODE, sleep, lambda: now[0])


def test_waits_through_pending_and_slows_down_when_asked(monkeypatch):
    sleeps, wait = poll(
        monkeypatch,
        [{"error": "authorization_pending"}, {"error": "slow_down", "interval": 10}, {"access_token": "gho_x"}],
    )
    assert wait() == "gho_x"
    assert sleeps == [5, 5, 10]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ({"error": "access_denied"}, "declined"),
        ({"error": "expired_token"}, "expired"),
        ({"error": "unsupported_grant_type", "error_description": "bad grant"}, "bad grant"),
    ],
)
def test_stops_with_a_reason(monkeypatch, answer, message):
    _, wait = poll(monkeypatch, [answer])
    with pytest.raises(ApiError, match=message):
        wait()


def test_gives_up_when_the_code_expires(monkeypatch):
    _, wait = poll(monkeypatch, [{"error": "authorization_pending"}] * 20)
    with pytest.raises(ApiError, match="expired"):
        wait()
