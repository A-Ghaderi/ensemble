"""What the client sends and accepts as text: a server can't put terminal escapes or hidden text on screen."""

from __future__ import annotations

from ensemble.client.api import incoming


def test_a_servers_answer_loses_escapes_and_invisible_characters():
    hostile = {
        "focus": "\x1b[2Jcleared\x1b]8;;https://evil.example\x07link\x1b]8;;\x07",
        "list": ["a\u202eexe.txt", "zero\u200bwidth", "bell\x07", "c1\x9bcontrol"],
        "kept": "line one\nline two\ttabbed — «quoted» ünïcode",
        "n": 3,
        "ok": True,
        "none": None,
        "\x1bkey": 1,
    }
    out = incoming(hostile)
    assert out["focus"] == "[2Jcleared]8;;https://evil.examplelink]8;;"
    assert out["list"] == ["aexe.txt", "zerowidth", "bell", "c1control"]
    assert out["kept"] == hostile["kept"]
    assert (out["n"], out["ok"], out["none"]) == (3, True, None)
    assert "key" in out
