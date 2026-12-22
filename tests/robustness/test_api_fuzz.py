"""Every route of the API, fed hostile input as a member, as an admin and as nobody: wrong types, nesting
a thousand deep, huge and invisible strings, path ids that aren't ids. The server answers 4xx (or 2xx
when the input happens to be valid), never 500, and is still healthy at the end."""

from __future__ import annotations

import json
import random
import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ensemble.server.app import create_app

SEED = 20261222
ROUNDS = 6
"""Hostile bodies per route and caller (with the fixed cases below, about 12,000 requests)."""

STRINGS = [
    "",
    " ",
    "x" * 100_000,
    "\x00\x01\x1b[2J\u202e\ufeff",
    "../../../../etc/passwd",
    "'; DROP TABLE members; --",
    "😀" * 1000,
    "%s%n%x",
    "\ud800",
    "a/b/../../c",
    "*" * 300,
    "${jndi:ldap://127.0.0.1/a}",
]
NUMBERS = [0, -1, 2**63, -(2**63) - 1, 1e308, -1e308, 0.5, True, False]
QUERY_STRINGS = [s for s in STRINGS if len(s) < 5000 and "\ud800" not in s]  # what a URL can carry
PATH_VALUES = ["0", "-1", "x" * 2000, "..", "%2e%2e", "%00", "null", "9" * 40, "ses_" + "a" * 40, "😀"]


def _value(rng: random.Random, depth: int = 0) -> Any:
    kind = rng.randrange(7 if depth < 3 else 4)
    if kind == 0:
        return rng.choice(STRINGS)
    if kind == 1:
        return rng.choice(NUMBERS)
    if kind == 2:
        return None
    if kind == 3:
        return rng.choice([[], {}, "", 0])
    if kind == 4:
        return [_value(rng, depth + 1) for _ in range(rng.randrange(4))]
    if kind == 5:
        return {rng.choice([*STRINGS[:6], "path", "session_id", "id"]): _value(rng, depth + 1) for _ in range(3)}
    return {"path": _value(rng, depth + 1), "session_id": _value(rng, depth + 1), "title": _value(rng, depth + 1)}


class Raw(str):
    """A request body sent as it is: JSON nested too deep for the client's own encoder, or not JSON."""


def _nested(depth: int) -> Raw:
    return Raw("[" * depth + "1" + "]" * depth)


def _bodies(rng: random.Random, fields: list[str]) -> Iterator[Any]:
    yield from ({}, [], "text", 7, _nested(1000), _nested(100_000), Raw('{"a": '), Raw("\xff\xfe"))
    for _ in range(ROUNDS):
        yield _value(rng)
        if fields:  # the route's own field names, with values of every wrong kind
            yield {name: _value(rng) for name in fields}


def _operations(api: TestClient) -> Iterator[tuple[str, str, list[str]]]:
    """(method, path template, body field names) for every operation the API documents."""
    schema = api.app.openapi()  # type: ignore[attr-defined]
    components = schema.get("components", {}).get("schemas", {})
    for path, item in schema["paths"].items():
        if path.endswith("/stream"):
            continue  # server-sent events: a request that never ends
        for method, op in item.items():
            body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
            ref = body.get("$ref", "")
            fields = list(components.get(ref.rsplit("/", 1)[-1], {}).get("properties", {})) if ref else []
            yield method.upper(), path, fields


def _path(template: str, values: dict[str, str], other: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), other), template)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    api = TestClient(create_app(db_path=str(tmp_path_factory.mktemp("db") / "e.db"), admin_token="adm"))
    made = api.post(
        "/api/v1/admin/projects", json={"name": "shop", "admin_name": "alice"}, headers={"Authorization": "Bearer adm"}
    )
    assert made.status_code == 200, made.text
    project = made.json()
    return api, project


def test_no_input_makes_the_server_fail(world):
    api, project = world
    rng = random.Random(SEED)
    pid = project["project"]["id"]
    callers = {
        "admin": {"Authorization": "Bearer adm"},
        "member": {"Authorization": f"Bearer {project['admin_token']}"},
        "nobody": {},
        "forged": {"Authorization": "Bearer " + "\x00" * 10},
    }
    failures: list[str] = []
    sent = 0
    operations = list(_operations(api))
    assert len(operations) > 40, "the API's operations weren't found"
    for method, template, fields in operations:
        for who, headers in callers.items():
            paths = [_path(template, {"pid": pid}, "x")]
            paths += [_path(template, {}, value) for value in rng.sample(PATH_VALUES, 2)]
            paths += [_path(template, {"pid": pid}, value) for value in rng.sample(PATH_VALUES, 2)]
            bodies = list(_bodies(rng, fields)) if method in ("POST", "PUT", "PATCH") else [None]
            for path in paths:
                for body in bodies:
                    limit = rng.choice(["-1", "0", "1e9", "x", "99999999999999999999"])
                    params = {"limit": limit, "session_id": rng.choice(QUERY_STRINGS)}
                    content = body if isinstance(body, Raw) or body is None else json.dumps(body)
                    sent += 1
                    try:
                        answer = api.request(
                            method, path, params=params, content=content,
                            headers={**headers, "Content-Type": "application/json"},
                        )  # fmt: skip
                    except Exception as error:  # an exception escaping the app is a 500 too
                        failures.append(f"{who} {method} {path[:80]} {str(body)[:80]}: raised {error!r}"[:400])
                        continue
                    if answer.status_code >= 500:
                        failures.append(
                            f"{who} {method} {path[:80]} {str(body)[:80]}: {answer.status_code} {answer.text}"[:400]
                        )
    assert not failures, f"{len(failures)} of {sent} requests failed:\n" + "\n".join(failures[:30])
    assert sent > 1000
    assert api.get("/api/v1/health").status_code == 200
