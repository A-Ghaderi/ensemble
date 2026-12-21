from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from ensemble.codeintel import (
    changed_ranges,
    definitions,
    extract_imports,
    line_delta,
    symbols_at,
    symbols_of_rewrite,
    symbols_of_snippets,
)
from ensemble.codeintel.symbols import interface_changes
from ensemble.paths import is_test_file


def defs(source: str, path: str) -> dict[str, tuple[int, int]]:
    return {d.name: (d.start, d.end) for d in definitions(textwrap.dedent(source), path)}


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


# ------------------------------------------------------------------ definitions


def test_python_defs_nested_decorated_async():
    d = defs(PY, "billing/invoice.py")
    assert d["RATE"] == (3, 3)
    assert "lower" not in d  # only UPPER_CASE module constants
    assert d["top"] == (6, 9)  # decorators included
    assert d["Invoice"] == (11, 21)
    assert d["Invoice.Line"] == (12, 14)
    assert d["Invoice.Line.amount"] == (13, 14)
    assert d["Invoice.total"] == (16, 18)
    assert d["Invoice.fetch"] == (20, 21)
    assert d["go"] == (23, 25)
    assert d["go.inner"] == (24, 25)


def test_python_unparsable_falls_back_to_indentation():
    src = "class A:\n    def f(self):\n        return (\n\ndef g():\n    pass\n"
    d = defs(src, "x.py")
    assert "A" in d
    assert "A.f" in d
    assert "g" in d


def test_symbols_at_innermost():
    assert symbols_at(PY, "x.py", [(14, 14)]) == ["Invoice.Line.amount"]
    assert symbols_at(PY, "x.py", [(16, 16)]) == ["Invoice.total"]  # decorator line
    assert symbols_at(PY, "x.py", [(11, 11)]) == ["Invoice"]
    assert symbols_at(PY, "x.py", [(1, 1)]) == []
    assert symbols_at(PY, "x.py", [(8, 8), (21, 21)]) == ["top", "Invoice.fetch"]


TS = """\
export class Cart {
  items: Item[] = [];
  async addItem(item: Item): Promise<void> {
    this.items.push(item);
  }
  get total(): number {
    return 1;
  }
}
export const computeTax = (amount: number): number => {
  return amount * 0.2;
};
export function checkout(cart: Cart) {
  if (cart) {
    return "}";
  }
}
export interface Item { price: number }
"""


def test_ts_defs():
    d = defs(TS, "web/cart.ts")
    assert d["Cart"] == (1, 9)
    assert d["Cart.addItem"] == (3, 5)
    assert d["Cart.total"] == (6, 8)
    assert d["computeTax"] == (10, 12)
    assert d["checkout"] == (13, 17)  # '}' inside a string ignored
    assert d["Item"] == (18, 18)
    assert "if" not in d
    assert "Cart.if" not in d
    assert "checkout.if" not in d


def test_js_defs_plain_function_and_arrow_ident():
    src = "function a() {\n  return 1;\n}\nconst b = async x => {\n  return x;\n};\n"
    d = defs(src, "x.js")
    assert d["a"] == (1, 3)
    assert d["b"] == (4, 6)


GO = """\
package billing

type Server struct {
\tdb string
}

func (s *Server) Handle(w int) {
\treturn
}

func (o Order) String() string {
\treturn ""
}

func NewServer() *Server {
\treturn nil
}
"""


def test_go_defs():
    d = defs(GO, "billing/server.go")
    assert d["Server"] == (3, 5)
    assert d["NewServer"] == (15, 17)
    # methods are found (name-level at least)
    assert any(n.endswith("Handle") for n in d)
    assert any(n.endswith("String") for n in d)


def test_go_methods_qualified_by_receiver():
    d = defs(GO, "billing/server.go")
    assert "Server.Handle" in d
    assert "Order.String" in d


RS = """\
pub struct Invoice {
    total: u64,
}

impl Invoice {
    pub fn total(&self) -> u64 {
        self.total
    }
}

impl Display for Invoice {
    fn fmt(&self, f: &mut Formatter) -> Result {
        Ok(())
    }
}

pub async fn run() {
}
"""


def test_rust_defs():
    d = definitions(RS, "src/invoice.rs")
    names = [x.name for x in d]
    assert "Invoice.total" in names
    assert "Invoice.fmt" in names  # `impl Trait for Type` qualifies by the type
    assert "run" in names
    assert symbols_at(RS, "src/invoice.rs", [(7, 7)]) == ["Invoice.total"]


JAVA = """\
package com.acme;

public class Invoice {
    private int x;

    public BigDecimal total(List<Item> items) {
        return null;
    }

    private static void helper() {
    }
}
"""


def test_java_defs():
    d = defs(JAVA, "src/main/java/com/acme/Invoice.java")
    assert d["Invoice"] == (3, 12)
    assert d["Invoice.total"] == (6, 8)
    assert d["Invoice.helper"] == (10, 11)


def test_ruby_defs():
    src = "class Invoice\n  def total\n    1\n  end\nend\n"
    d = defs(src, "app/invoice.rb")
    assert "Invoice" in d
    assert "Invoice.total" in d


def test_oversized_source_is_skipped():
    big = "x = 1\n" * 400_000
    assert definitions(big, "x.py") == []


def test_changed_ranges_and_line_delta():
    old = "a\nb\nc\n"
    new = "a\nB\nc\nd\n"
    o, n = changed_ranges(old, new)
    assert o == [(2, 2), (4, 4)]
    assert n == [(2, 2), (4, 4)]
    assert line_delta(old, new) == (2, 1)


# ------------------------------------------------------------------ imports


def make_repo(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


def test_python_imports(tmp_path):
    make_repo(
        tmp_path,
        {
            "billing/__init__.py": "",
            "billing/money.py": "",
            "billing/invoice.py": "",
            "billing/tax/__init__.py": "",
            "billing/tax/vat.py": "",
            "src/core/__init__.py": "",
            "src/core/models.py": "",
            "util.py": "",
        },
    )
    src = textwrap.dedent("""\
        import os, json
        import util
        import billing.money as m
        from billing import invoice
        from core.models import Order
        from . import vat
        from .. import money
        from ..invoice import Invoice
        from requests import get
        def f():
            import billing.money
        """)
    found = extract_imports(str(tmp_path), "billing/tax/calc.py", src)
    assert "util.py" in found
    assert "billing/money.py" in found
    assert "billing/invoice.py" in found
    assert "src/core/models.py" in found  # src/ layout
    assert "billing/tax/vat.py" in found  # relative `from . import module`
    assert "billing/invoice.py" in found
    assert not any("os" in f or "json" in f or "requests" in f for f in found)
    assert len(found) == len(set(found))


def test_python_import_excludes_self(tmp_path):
    make_repo(tmp_path, {"a.py": ""})
    assert extract_imports(str(tmp_path), "a.py", "import a\n") == []


def test_python_multiline_from_import(tmp_path):
    make_repo(tmp_path, {"pkg/__init__.py": "", "pkg/mod_a.py": "", "pkg/mod_b.py": ""})
    found = extract_imports(str(tmp_path), "main.py", "from pkg import (\n    mod_a,\n    mod_b,\n)\n")
    assert "pkg/mod_a.py" in found
    assert "pkg/mod_b.py" in found


def test_ts_imports(tmp_path):
    make_repo(
        tmp_path,
        {
            "web/src/api/index.ts": "",
            "web/src/money.ts": "",
            "web/src/cart/Cart.tsx": "",
            "web/src/util.js": "",
            "src/shared/types.ts": "",
        },
    )
    src = textwrap.dedent("""\
        import { Money } from './money';
        import type { Api } from "./api";
        import Cart from './cart/Cart';
        export * from './util';
        const lazy = import('./money');
        const x = require("./util");
        import React from 'react';
        import { T } from '@/shared/types';
        """)
    found = extract_imports(str(tmp_path), "web/src/checkout.ts", src)
    assert set(found) == {
        "web/src/money.ts",
        "web/src/api/index.ts",
        "web/src/cart/Cart.tsx",
        "web/src/util.js",
        "src/shared/types.ts",
    }


def test_ts_parent_relative(tmp_path):
    make_repo(tmp_path, {"web/billing/api.ts": ""})
    assert extract_imports(str(tmp_path), "web/checkout/page.tsx", "import { pay } from '../billing/api'\n") == [
        "web/billing/api.ts"
    ]


def test_go_imports(tmp_path):
    make_repo(
        tmp_path,
        {
            "billing/money.go": "",
            "billing/money_test.go": "",
            "billing/README.md": "",
            "cmd/server/main.go": "",
        },
    )
    src = textwrap.dedent("""\
        package main

        import (
            "fmt"
            "github.com/acme/shop/billing"
        )
        import x "github.com/acme/shop/billing"
        """)
    found = extract_imports(str(tmp_path), "cmd/server/main.go", src)
    assert found == ["billing/money.go"]


def test_rust_imports(tmp_path):
    make_repo(
        tmp_path,
        {
            "src/lib.rs": "",
            "src/money.rs": "",
            "src/billing/mod.rs": "",
            "src/billing/invoice.rs": "",
        },
    )
    src = "mod money;\npub mod billing;\nuse crate::billing::invoice::Invoice;\nuse std::fmt;\n"
    found = extract_imports(str(tmp_path), "src/lib.rs", src)
    assert set(found) == {"src/money.rs", "src/billing/mod.rs", "src/billing/invoice.rs"}


def test_java_imports(tmp_path):
    make_repo(tmp_path, {"src/main/java/com/acme/Money.java": ""})
    src = "import com.acme.Money;\nimport java.util.List;\n"
    assert extract_imports(str(tmp_path), "src/main/java/com/acme/Invoice.java", src) == [
        "src/main/java/com/acme/Money.java"
    ]


def test_unknown_language_and_missing_root(tmp_path):
    assert extract_imports(str(tmp_path), "README.md", "import x from './y'") == []
    assert extract_imports(str(tmp_path / "nope"), "a.py", "import b\n") == []


def test_symbols_of_snippets_and_rewrite():
    assert symbols_of_snippets("x.py", PY, ["return 2", "not present"]) == ["Invoice.total"]
    assert symbols_of_rewrite("x.py", "", PY) == []  # new file
    assert symbols_of_rewrite("x.py", PY, PY.replace("return 2", "return 22")) == ["Invoice.total"]


def test_signatures_are_headers_without_bodies():
    from ensemble.codeintel import signatures

    assert signatures(PY, "x.py") == [
        "def top()",
        "class Invoice",
        "class Line",
        "def amount(self)",
        "def total(self)",
        "async def fetch(self)",
        "async def go()",
        "def inner()",
    ]
    assert "RATE = 3" not in signatures(PY, "x.py")  # a constant's value is not a signature
    assert signatures(PY, "x.py", ["Invoice.total"]) == ["def total(self)"]
    assert signatures(PY, "x.py", []) == []
    multi = "def f(a,\n      b: int = 2,\n      ) -> str:\n    return ''\n"
    assert signatures(multi, "m.py") == ["def f(a, b: int = 2, ) -> str"]
    ts = "export async function load(url: string): Promise<Data> {\n  return fetch(url)\n}\n"
    assert signatures(ts, "a.ts") == ["export async function load(url: string): Promise<Data>"]
    go = "func (s *Server) Handle(w http.ResponseWriter, r *http.Request) {\n}\n"
    assert signatures(go, "s.go") == ["func (s *Server) Handle(w http.ResponseWriter, r *http.Request)"]
    long = "def g(" + ", ".join(f"arg{i}" for i in range(60)) + "):\n    pass\n"
    assert len(signatures(long, "g.py")[0]) == 160


def test_interface_changes_finds_removed_and_reshaped_public_definitions():
    from ensemble.codeintel import interface_changes

    before = "def minutes(text: str) -> float:\n    return 1.0\n\n\ndef _private(x):\n    return x\n"
    assert interface_changes("noise.py", [before], "def _private(x, y):\n    return x\n") == [
        {"symbol": "minutes", "kind": "removed", "before": "def minutes(text: str) -> float", "after": None}
    ]
    widened = "def minutes(text: str, flag: str = '--for') -> float:\n    return 1.0\n"
    assert interface_changes("noise.py", [before], widened)[0]["after"] == widened.splitlines()[0][:-1]
    assert interface_changes("noise.py", [before], before.replace("1.0", "2.0")) == []  # bodies don't count
    # a snippet cut out of a class names the method without its class
    method = "    def total(self, items):\n        return sum(items)\n"
    after = "class Cart:\n    def total(self, items):\n        return 0\n"
    assert interface_changes("cart.py", [method], after) == []
    assert interface_changes("cart.py", [method], "class Cart:\n    pass\n")[0]["symbol"] == "total"


def test_a_rename_reports_what_replaces_the_old_name():
    from ensemble.codeintel import interface_changes

    old = "def ago(ts, now=None):\n    return ''\n"
    new = "def relative(ts, now=None):\n    return ''\n\n\ndef helper():\n    pass\n"
    assert interface_changes("h.py", [old], new, [new]) == [
        {"symbol": "ago", "kind": "removed", "before": "def ago(ts, now=None)", "after": None},
        {"symbol": "relative", "kind": "added", "before": "", "after": "def relative(ts, now=None)"},
        {"symbol": "helper", "kind": "added", "before": "", "after": "def helper()"},
    ]
    assert interface_changes("h.py", [""], new) == []  # only additions: nothing for anyone to fix


def test_ruby_requires(tmp_path):
    make_repo(tmp_path, {"lib/ledger/money.rb": "", "lib/ledger.rb": "", "lib/ledger/account.rb": "", "app.rb": ""})
    src = textwrap.dedent("""\
        require "json"
        require "ledger"
        require_relative "money"
        require_relative('../../app')
        require_relative "../outside"
        # require_relative "commented"
        """)
    found = extract_imports(str(tmp_path), "lib/ledger/account.rb", src)
    assert found == ["lib/ledger.rb", "lib/ledger/money.rb", "app.rb"]


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_users.py",
        "pkg/tests/helpers.py",
        "test_x.py",
        "a/b_test.go",
        "spec/x_spec.rb",
        "test/account_test.rb",
        "src/x.test.ts",
        "web/__tests__/a.js",
        "src/FooTest.java",
    ],
)
def test_tests_have_no_interface(path):
    before = "def test_get_user():\n    pass\n\nfunction helper() {}\n"
    assert interface_changes(path, [before], "") == []


@pytest.mark.parametrize("path", ["shop/users.py", "src/contest.py", "lib/testing_tools.rb", "src/latest.ts"])
def test_code_named_like_tests_still_has_one(path):
    assert is_test_file(path) is False
