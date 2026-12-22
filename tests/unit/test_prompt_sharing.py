"""How much of a prompt becomes the session's focus that teammates see."""

from __future__ import annotations

import pytest

from ensemble.redact import share_level, shared_focus, task_of

LONG = (
    "You are bob, one of 3 developers changing this checkout at the same time. "
    "Add input validation to total() in shop/cart.py. Here is the traceback:\n"
    "File /Users/bob/shop/cart.py, line 3, customer bob@example.com, order 12345678"
)


def test_task_is_the_first_sentence_that_says_what_to_do():
    assert task_of(LONG) == "Add input validation to total() in shop/cart.py."
    assert (
        task_of("hi! fix the flaky test in tests/test_api.py please")
        == "fix the flaky test in tests/test_api.py please"
    )
    assert len(task_of("x" * 500)) == 200


def test_levels():
    assert share_level(True) == "task"  # the old stored default
    assert share_level(None) == "task"
    assert share_level("full") == "full"
    assert share_level(False) == share_level("off") == "off"


def test_what_teammates_see_at_each_level():
    assert shared_focus(LONG, "task") == "Add input validation to total() in shop/cart.py."
    assert shared_focus(LONG, "off") is None
    full = shared_focus(LONG, "full")
    assert full is not None
    assert "traceback" in full
    assert "\n" not in full


@pytest.mark.parametrize(
    ("prompt", "hidden"),
    [
        ("Email jane.doe@acme.com about the invoice export", "jane.doe@acme.com"),
        ("Fix the bug in https://ci.acme.internal/job/123 output", "ci.acme.internal"),
        ("Read /Users/jane/projects/x and fix the import", "/Users/jane"),
        ("Refund order 9876543210 for the customer", "9876543210"),
        ("Use the key sk-ant-abcdefghijklmnopqrstuvwxyz to call the API", "sk-ant-"),
    ],
)
def test_task_level_masks_personal_details_and_secrets(prompt, hidden):
    focus = shared_focus(prompt, "task")
    assert focus is not None
    assert hidden not in focus


def test_interface_changes_leave_without_headers_when_signatures_are_off():
    from ensemble.redact import shared_interface

    changes = [{"symbol": "f", "before": "def f(token='sk-ant-abcdefghijklmnopqrstuv')", "after": None}]
    assert shared_interface(changes, headers=False) == [{"symbol": "f", "kind": "removed", "before": "", "after": None}]
    [shared] = shared_interface(changes, headers=True)
    assert "sk-ant-abcdefghijklmnopqrstuv" not in str(shared["before"])


def test_a_sentence_wrapped_over_two_lines_stays_one():
    prompt = "You are alice, one of 2 developers on depot, a small\nPython project. Fix the rounding in totals."
    assert task_of(prompt) == "Fix the rounding in totals."
    assert task_of("Your issue:\n\n# Weights in grams\n\nThe scales report grams.") == "Weights in grams"
    assert task_of("fix the login bug\n- it crashes on an empty password") == "fix the login bug"


def test_a_labelled_task_wins_over_the_context_before_it():
    prompt = (
        "You are bob, one of 2 developers changing this checkout of shop, a small Python project, at the same "
        "time. Everyone shares one remote, `origin`, and works on `main`.\n\nYour issue:\n\n"
        "EU carts are a cent short. Three items at 333 cents should total 1199.\n\nHow to finish:\n1. Commit."
    )
    assert task_of(prompt) == "EU carts are a cent short."
    assert task_of("We use Django 5.\n\n## Task\n\nAdd a /health endpoint.") == "Add a /health endpoint."
    assert task_of("Context: monorepo.\nBug: the login page 500s.") == "Context: monorepo."  # inline, not a label
    assert task_of("The task: fix the flaky test.") == "The task: fix the flaky test."
