"""Pull-request review (pure) and the GitHub plumbing that needs no network: signatures and App JWTs."""

from __future__ import annotations

import base64
import difflib
import hashlib
import hmac
import json
import random

import pytest

from ensemble.daemon.gitstate import parse_diff
from ensemble.server.github import app_jwt, verify_signature
from ensemble.server.pulls import (
    COMMENT_MARKER,
    check_output,
    comment_body,
    conclusion,
    pull_changes,
    ranges_from_patch,
    review,
)

# --------------------------------------------------------------------------- patches


def test_patch_with_context_yields_the_changed_base_lines():
    patch = (
        "@@ -1,7 +1,8 @@\n"
        " a\n"
        " b\n"
        "-c\n"
        "+C\n"
        "+C2\n"
        " d\n"
        " e\n"
        "+inserted\n"
        " f\n"
        "-g\n"
        "@@ -20,3 +21,2 @@ def tail():\n"
        " x\n"
        "-y\n"
        " z\n"
        "\\ No newline at end of file"
    )
    assert ranges_from_patch(patch) == [[3, 4], [6, 6], [7, 8], [21, 22]]


def test_patch_parsing_agrees_with_the_daemons_zero_context_diff():
    """GitHub sends patches with 3 lines of context; the daemon parses -U0. Both must agree."""
    rng = random.Random(5)
    for _ in range(400):
        old = [f"l{i}" for i in range(rng.randint(1, 40))]
        new = list(old)
        for _ in range(rng.randint(1, 5)):
            i = rng.randrange(len(new) + 1)
            roll = rng.random()
            if roll < 0.4 and i < len(new):
                new[i] += "x"
            elif roll < 0.7:
                new[i:i] = [f"n{rng.randint(0, 999)}" for _ in range(rng.randint(1, 3))]
            elif i < len(new) and len(new) > 1:
                del new[i]
        if old == new:
            continue
        with_context = "\n".join(difflib.unified_diff(old, new, lineterm="", n=3))
        zero = "\n".join(difflib.unified_diff(old, new, lineterm="", n=0))
        (daemon_view,) = parse_diff("diff --git a/f b/f\n" + zero)
        assert ranges_from_patch(with_context.split("\n", 2)[2]) == daemon_view.base_ranges, (old, new)


def test_pull_changes_maps_github_statuses():
    files = [
        {"filename": "src/a.py", "status": "modified", "patch": "@@ -2 +2 @@\n-x\n+y", "sha": "new1"},
        {"filename": "src/new.py", "status": "added", "sha": "new2"},
        {"filename": "src/old.py", "status": "removed"},
        {"filename": "img.png", "status": "modified", "changes": 0},
        {"filename": "big.json", "status": "modified", "changes": 9000},
        {"filename": "b/moved.py", "previous_filename": "a/moved.py", "status": "renamed", "sha": "new3"},
    ]
    changes = pull_changes(files, {"src/a.py": "base1"})
    assert changes["src/a.py"] == {
        "status": "modified",
        "ranges": [[2, 3]],
        "symbols": [],
        "base_blob": "base1",
        "blob": "new1",
    }
    assert changes["src/new.py"]["status"] == "added"
    assert changes["src/old.py"]["status"] == "deleted"
    assert changes["img.png"]["status"] == "binary"
    assert (changes["big.json"]["status"], changes["big.json"]["ranges"]) == ("modified", [])
    assert (changes["a/moved.py"]["status"], changes["b/moved.py"]["status"]) == ("deleted", "added")


# --------------------------------------------------------------------------- review


def claim(member_id, name, pattern, mode="soft", symbol=None, reason=None):
    return {
        "member_id": member_id,
        "member_name": name,
        "pattern": pattern,
        "mode": mode,
        "symbol": symbol,
        "reason": reason,
    }


def intent(member_id, name, title, scope):
    return {"member_id": member_id, "member_name": name, "title": title, "scope": scope}


def workspace(wid, member_id, name, branch, files):
    return {"id": wid, "member_id": member_id, "member_name": name, "branch": branch, "files": files}


def modified(ranges, base_blob="b1", blob=None):
    return {"status": "modified", "ranges": ranges, "symbols": [], "base_blob": base_blob, "blob": blob}


PR = {"billing/tax.py": modified([[10, 12]]), "docs/notes.md": modified([[1, 2]])}


def test_review_lists_other_members_work_and_never_the_authors():
    findings = review(
        PR,
        author_id="m_aref",
        head_ref="aref/vat",
        claims=[
            claim("m_sara", "sara", "billing/**", "exclusive", reason="rewriting tax rules"),
            claim("m_aref", "aref", "billing/**", "exclusive"),  # the author's own: fine
            claim("m_mike", "mike", "docs/*.md"),
        ],
        intents=[intent("m_lena", "lena", "Docs overhaul", ["docs/**"]), intent("m_aref", "aref", "VAT", ["**"])],
        workspaces=[
            workspace("w1", "m_sara", "sara", "sara/tax", {"billing/tax.py": modified([[11, 13]])}),
            workspace("w2", "m_aref", "aref", "aref/vat", {"billing/tax.py": modified([[10, 12]])}),  # the PR itself
            workspace("w3", "m_mike", "mike", "mike/x", {"billing/tax.py": modified([[40, 41]])}),  # far away
        ],
    )
    summary = [(f["kind"], f["member"], f["path"], f["severity"]) for f in findings]
    assert summary == [
        ("claim", "sara", "billing/tax.py", "high"),
        ("merge", "sara", "billing/tax.py", "high"),
        ("claim", "mike", "docs/notes.md", "medium"),
        ("intent", "lena", "docs/notes.md", "low"),
    ]
    assert "rewriting tax rules" in findings[0]["message"]
    assert "lines 10–11" in findings[1]["message"]
    assert "sara/tax" in findings[1]["message"]


def test_a_pr_from_an_unknown_author_is_compared_with_everyone():
    findings = review(
        PR,
        author_id=None,
        head_ref="dependabot/x",
        claims=[],
        intents=[],
        workspaces=[workspace("w1", "m_sara", "sara", "sara/tax", {"billing/tax.py": modified([[12, 12]])})],
    )
    assert [(f["kind"], f["member"]) for f in findings] == [("merge", "sara")]


def test_conclusion_blocks_only_under_the_strict_policy():
    high = [{"path": "a", "kind": "claim", "severity": "high", "member": "s", "message": "m"}]
    medium = [{**high[0], "severity": "medium"}]
    assert conclusion([], "strict") == "success"
    assert conclusion(high, "guarded") == "neutral"
    assert conclusion(high, "strict") == "failure"
    assert conclusion(medium, "strict") == "neutral"


def test_rendering():
    findings = [{"path": "a|b.py", "kind": "claim", "severity": "high", "member": "sara", "message": "x | y"}]
    output = check_output(findings, "failure")
    assert output["title"] == "1 overlap with the team's work (1 high)"
    assert "blocked by project policy" in output["summary"]
    assert "x \\| y" in output["summary"]  # pipes can't break the table
    assert check_output([], "success")["title"] == "No conflicts with the team's work"
    assert comment_body(findings).startswith(COMMENT_MARKER)
    assert "resolved" in comment_body([])


# --------------------------------------------------------------------------- signatures and JWTs


def test_webhook_signatures():
    body = b'{"zen": "Keep it logically awesome."}'
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert verify_signature("s3cret", body, good)
    assert not verify_signature("s3cret", body + b" ", good)
    assert not verify_signature("other", body, good)
    assert not verify_signature("s3cret", body, None)
    assert not verify_signature("", body, good)
    assert not verify_signature("s3cret", body, good.replace("sha256=", "sha1="))


def test_app_jwt_is_a_valid_rs256_token():
    crypto = pytest.importorskip("cryptography")
    del crypto
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    token = app_jwt("12345", pem, now=1_700_000_000)
    header, claims, signature = token.split(".")

    def decode(part: str) -> bytes:
        return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))

    assert json.loads(decode(header)) == {"alg": "RS256", "typ": "JWT"}
    assert json.loads(decode(claims)) == {"iat": 1_699_999_940, "exp": 1_700_000_540, "iss": "12345"}
    key.public_key().verify(decode(signature), f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
