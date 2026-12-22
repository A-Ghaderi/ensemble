"""``ensemble plan``'s checking of the model's answer, and what the model is sent."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys

import pytest

from ensemble import planning

STATUS = {
    "intents": [
        {"member_name": "sara", "title": "Rework tax rates", "scope": ["src/tax.py"]},
        {"member_name": "me", "title": "My own work", "scope": ["src/mine.py"]},
    ],
    "claims": [{"member_name": "mike", "pattern": "migrations/**", "reason": "schema change"}],
}


def answer(*parts: dict, notes: str = "") -> dict:
    return {"parts": list(parts), "notes": notes}


def part(title: str, files: list[str], member: str = "", depends_on: list[int] | None = None) -> dict:
    return {
        "title": title,
        "description": f"do {title}",
        "files": files,
        "depends_on": depends_on or [],
        "member": member,
    }


def test_parse_cleans_files_members_and_dependencies() -> None:
    plan = planning.parse(
        answer(
            part("API", ["./src/api.py", "/etc/passwd", "../x.py", ".github/workflows/ci.yml", "src/api.py"], "alice"),
            part("UI", ["web/ui.js"], "mallory", depends_on=[1, 2, 9]),
            {"title": "  ", "files": []},
            "junk",
        ),
        "task",
        ["alice", "bob"],
        8,
    )
    assert [p["number"] for p in plan["parts"]] == [1, 2]
    assert plan["parts"][0]["files"] == ["src/api.py", ".github/workflows/ci.yml"]
    assert plan["parts"][1]["member"] == "bob"  # not a member given: reassigned to the least loaded
    assert plan["parts"][1]["depends_on"] == [1]  # itself and unknown parts dropped


def test_parse_caps_parts_and_assigns_round_robin() -> None:
    plan = planning.parse(answer(*(part(f"p{i}", [f"f{i}.py"]) for i in range(5))), "t", ["a", "b"], 3)
    assert [p["member"] for p in plan["parts"]] == ["a", "b", "a"]
    assert [p["member"] for p in planning.parse(answer(part("x", [])), "t", [], 3)["parts"]] == [""]


def test_problems_name_shared_files_and_teammates_work_but_not_changelogs_or_mine() -> None:
    plan = planning.parse(
        answer(
            part("A", ["src/api.py", "CHANGELOG.md", "src/mine.py"]),
            part("B", ["src/*.py", "CHANGELOG.md"]),
            part("C", ["src/tax.py", "migrations/0002.sql"]),
        ),
        "t",
        [],
        8,
    )
    found = planning.problems(plan, STATUS, "me")
    assert any(p.startswith("Parts 1 and 2 both change src/api.py") for p in found)
    assert not any("CHANGELOG" in p for p in found)
    assert any("Part 3 changes src/tax.py" in p and 'sara\'s "Rework tax rates"' in p for p in found)
    assert any("Part 3 changes migrations/0002.sql" in p and "mike" in p for p in found)
    assert not any("My own work" in p for p in found)


def test_make_plan_sends_files_outlines_and_live_work(tmp_path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "reports.py").write_text("def export_report(rows: list) -> str:\n    return ''\n")
    (tmp_path / "src" / "other.py").write_text("X = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    seen: dict = {}

    def ask(system: str, user: str, schema: dict) -> dict:
        seen.update(json.loads(user), system=system, schema=schema)
        return answer(part("CSV export", ["src/reports.py"], "bob"), notes="small")

    plan = planning.make_plan(ask, "Add CSV export to reports", str(tmp_path), STATUS, "me", ["bob"], 4)
    assert plan is not None
    assert plan["parts"][0]["member"] == "bob"
    assert plan["notes"] == "small"
    assert seen["repository_files"] == ["src/other.py", "src/reports.py"]
    assert seen["outlines_of_relevant_files"] == {"src/reports.py": ["def export_report(rows: list) -> str"]}
    assert {w["owner"] for w in seen["existing_work"]} == {"sara", "mike"}  # not my own
    assert seen["max_parts"] == 4
    assert seen["schema"] is planning.SCHEMA
    assert planning.make_plan(lambda *_: None, "t", str(tmp_path), {}, "me", [], 4) is None
    assert planning.make_plan(lambda *_: {"parts": []}, "t", str(tmp_path), {}, "me", [], 4) is None


def test_message_and_summary_say_who_does_what() -> None:
    plan = planning.parse(
        answer(
            part("Add parser", ["src/p.py"], "alice"), part("Use parser", ["src/u.py"], "bob", [1]), notes="1 first"
        ),
        "Parse things",
        ["alice", "bob"],
        8,
    )
    text = planning.message_for(plan, plan["parts"][1], "alice")
    assert 'alice planned "Parse things" in 2 part(s). Yours is part 2: Use parser' in text
    assert "Files: src/u.py" in text
    assert "Wait for: part 1 (alice: Add parser)" in text
    assert "declare it as your intent" in text
    log = planning.summary(plan)
    assert "2. Use parser [bob] (after 1)" in log
    assert log.endswith("1 first")


@pytest.mark.skipif(sys.platform == "win32", reason="the fake CLI is a #! script")
def test_cli_asker_sends_the_input_on_stdin_with_no_tools(tmp_path) -> None:
    fake = tmp_path / "claude"
    record = tmp_path / "args.json"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"json.dump({{'argv': sys.argv[1:], 'stdin': sys.stdin.read()}}, open({str(record)!r}, 'w'))\n"
        "print(json.dumps({'is_error': False, 'structured_output': {'parts': [], 'notes': 'ok'}}))\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    ask = planning.cli_asker(str(fake))
    assert ask("SYS", '{"task": "x"}', planning.SCHEMA) == {"parts": [], "notes": "ok"}
    sent = json.loads(record.read_text())
    assert sent["stdin"] == '{"task": "x"}'
    assert sent["argv"][sent["argv"].index("--tools") + 1] == ""
    assert sent["argv"][sent["argv"].index("--system-prompt") + 1] == "SYS"
    fake.write_text("#!/bin/sh\nexit 3\n")
    assert ask("SYS", "{}", planning.SCHEMA) is None


def test_choose_asker_without_any_model(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("ENSEMBLE_CLAUDE_BIN", raising=False)
    assert planning.choose_asker("claude-code") is None
    monkeypatch.setenv("ENSEMBLE_CLAUDE_BIN", os.sep + "bin" + os.sep + "claude-fake")
    assert planning.choose_asker("claude-code") is not None
