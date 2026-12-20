"""Mapping Claude Code edit tool calls onto code intelligence."""

import textwrap

from ensemble.integrations.claude_code.edits import AppliedEdit, applied, pending_symbols, target_path

PY = textwrap.dedent("""\
    import os

    RATE = 3
    lower = 4

    @decorator
    @other
    def top():
        pass

    class Invoice:
        class Line:
            def amount(self):
                return 1

        @property
        def total(self):
            return 2

        async def fetch(self):
            pass

    async def go():
        def inner():
            pass
    """)


def test_pending_symbols_edit():
    assert pending_symbols("x.py", PY, "Edit", {"old_string": "return 2", "new_string": "return 3"}) == [
        "Invoice.total"
    ]
    assert pending_symbols("x.py", PY, "Edit", {"old_string": "not present", "new_string": ""}) == []
    assert pending_symbols("x.py", None, "Edit", {"old_string": "x"}) == []


def test_pending_symbols_multiedit():
    syms = pending_symbols(
        "x.py",
        PY,
        "MultiEdit",
        {
            "edits": [
                {"old_string": "return 1", "new_string": "return 10"},
                {"old_string": "async def go():", "new_string": "async def go2():"},
                {"old_string": "missing", "new_string": "x"},
            ]
        },
    )
    assert syms == ["Invoice.Line.amount", "go"]


def test_pending_symbols_write():
    assert pending_symbols("x.py", "", "Write", {"content": PY}) == []  # new file
    assert pending_symbols("x.py", PY, "Write", {"content": PY.replace("return 2", "return 22")}) == ["Invoice.total"]
    added = PY + "\ndef brand_new():\n    pass\n"
    assert "brand_new" in pending_symbols("x.py", PY, "Write", {"content": added})


def test_pending_symbols_tools_without_text_edits():
    assert pending_symbols("x.py", PY, "NotebookEdit", {}) == []
    assert pending_symbols("x.py", PY, "Bash", {}) == []


def test_applied():
    after = PY.replace("return 2", "return 2  # changed\n        return 3")
    assert applied(
        "x.py", after, "Edit", {"old_string": "return 2", "new_string": "return 2  # changed\n        return 3"}
    ) == AppliedEdit(["Invoice.total"], 2, 1, ["def total(self)"])
    assert applied(
        "x.py",
        PY,
        "MultiEdit",
        {
            "edits": [
                {"old_string": "return 0", "new_string": "return 1"},
                {"old_string": "pass\n", "new_string": "async def fetch(self):"},
            ]
        },
    ) == AppliedEdit(["Invoice.Line.amount", "Invoice.fetch"], 2, 2, ["def amount(self)", "async def fetch(self)"])
    written = applied("x.py", PY, "Write", {"content": PY})  # a new file: every definition it holds
    assert (written.symbols, written.lines_added, written.lines_removed) == ([], len(PY.splitlines()), 0)
    assert "def total(self)" in written.signatures
    assert applied("x.py", PY, "Bash", {}) == AppliedEdit([], 0, 0)


def test_target_path():
    assert target_path({"file_path": "/r/a.py"}) == "/r/a.py"
    assert target_path({"notebook_path": "/r/n.ipynb"}) == "/r/n.ipynb"
    assert target_path({}) == ""


def test_an_edit_that_deletes_a_function_reports_it():
    after = "def describe(m):\n    return m\n"
    old = "def minutes(text: str) -> float:\n    return 1.0\n\n\n"
    change = applied("noise.py", after, "Edit", {"old_string": old + "def describe", "new_string": "def describe"})
    assert change.interface == [
        {"symbol": "minutes", "kind": "removed", "before": "def minutes(text: str) -> float", "after": None}
    ]


def test_a_write_compares_against_what_it_replaced():
    before = "def total(items):\n    return sum(items)\n"
    after = "def total(items, tax):\n    return sum(items) * tax\n"
    change = applied("cart.py", after, "Write", {"content": after}, before)
    assert change.interface == [
        {"symbol": "total", "kind": "changed", "before": "def total(items)", "after": "def total(items, tax)"}
    ]
    assert applied("cart.py", after, "Write", {"content": after}).interface == []
