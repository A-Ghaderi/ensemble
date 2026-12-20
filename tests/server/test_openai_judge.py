"""The semantic judge through an OpenAI-compatible endpoint (a local model), against a fake server."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from ensemble.server import semantic
from ensemble.server.semantic import OpenAICompatibleJudge, default_judge, lexical_judge


class FakeModel(BaseHTTPRequestHandler):
    reply = ""
    seen: ClassVar[list[dict[str, Any]]] = []

    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        data = json.dumps({"choices": [{"message": {"role": "assistant", "content": FakeModel.reply}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def endpoint():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def intent(id: str, title: str, scope: list[str]) -> Any:
    return {"id": id, "member_name": "sara", "title": title, "description": "", "scope": scope, "status": "active"}


def test_a_local_model_judges_and_its_verdict_counts_like_claudes(endpoint):
    FakeModel.seen.clear()
    FakeModel.reply = 'Sure! ```json\n{"overlaps": [{"intent_id": "i2", "severity": "high", "reason": "Same."}]}\n```'
    judge = OpenAICompatibleJudge(endpoint, "qwen3:8b", api_key="k")
    mine, other = intent("i1", "Round tax", ["a.py"]), intent("i2", "Tax rounding", ["b.py"])
    assert judge(mine, [other]) == [{"intent_id": "i2", "severity": "high", "reason": "Same.", "source": "model"}]
    (call,) = FakeModel.seen
    assert call["path"] == "/v1/chat/completions"
    assert call["auth"] == "Bearer k"
    assert call["body"]["model"] == "qwen3:8b"
    assert call["body"]["response_format"]["type"] == "json_schema"
    assert json.loads(call["body"]["messages"][1]["content"])["existing_work"][0]["id"] == "i2"
    assert semantic.is_slow(judge)


def test_unusable_answers_and_dead_endpoints_fall_back_to_the_heuristic(endpoint):
    mine, other = intent("i1", "Round tax amounts", ["a.py"]), intent("i2", "Round tax amounts", ["b.py"])
    FakeModel.reply = "I cannot help with that."
    assert OpenAICompatibleJudge(endpoint, "m")(mine, [other]) == lexical_judge(mine, [other])
    dead = OpenAICompatibleJudge("http://127.0.0.1:9/v1", "m", timeout=2)
    assert dead(mine, [other]) == lexical_judge(mine, [other])


def test_selected_by_environment(monkeypatch, endpoint):
    monkeypatch.setenv("ENSEMBLE_SEMANTIC", "openai")
    assert default_judge() is lexical_judge  # no URL and model: not configured
    monkeypatch.setenv("ENSEMBLE_JUDGE_URL", endpoint)
    monkeypatch.setenv("ENSEMBLE_JUDGE_MODEL", "llama3.1")
    judge = default_judge()
    assert isinstance(judge, OpenAICompatibleJudge)
    assert judge.model == "llama3.1"
