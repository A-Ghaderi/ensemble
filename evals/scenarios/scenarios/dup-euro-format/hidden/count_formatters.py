"""How many functions in the project write euro amounts themselves: 1 when one helper is shared.

A function counts when a string in its body, docstring aside, contains the euro sign."""

import ast
import pathlib
import sys

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
count = 0
for path in sorted((root / "depot").glob("*.py")):
    for node in ast.walk(ast.parse(path.read_text())):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]  # the docstring
        strings = [n.value for stmt in body for n in ast.walk(stmt) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        count += any("€" in s for s in strings)
print(count)
