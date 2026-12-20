import re
import time

from ensemble.cli.commands import noise

DAYS = r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun)"


def _ten_am() -> float:
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 10, 0, 0, 0, 0, -1))


def test_same_day_shows_the_time():
    now = _ten_am()
    text = noise.ends(now + 3600 + 120, now)
    assert text.startswith("ends in 1h")
    assert text.endswith("(at 11:02)")


def test_another_day_shows_the_weekday():
    now = _ten_am()
    later = now + 3 * 86400
    text = noise.ends(later, now)
    assert re.search(rf"\(at {DAYS} 10:00\)$", text), text
    assert time.strftime("%a", time.localtime(later)) in text


def test_list_and_confirmation_use_it(capsys, monkeypatch):
    class FakeClient:
        def mutes(self):
            return [{"id": 1, "path": "docs/**", "about": "", "kind": "", "ends_at": time.time() + 7200}]

        def feedback_summary(self):
            return {"quiet": []}

    noise._list(FakeClient(), False)
    assert re.search(r"ends in 1h59m \(at \d\d:\d\d\)", capsys.readouterr().out)
