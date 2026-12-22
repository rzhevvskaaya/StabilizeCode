"""Anchor Break Rate: did the repair actually leave the wrong logic of the failed attempt?

The review defines it as "% of cases where the erroneous logic changed" but gives no formula, so
this module *operationalises* it (state this choice in the thesis text - and tune ``tau``):

* ``ast_distance``     : 1 - similarity of the *alpha-normalised* AST token sequences of the failed
                         and repaired code (identifiers renamed by first occurrence, docstrings /
                         comments / formatting ignored). 0 = same logic, 1 = completely different.
* ``anchor_break``     : ast_distance >= tau          (PRIMARY structural definition)
* ``behavior_changed`` : outputs on the dev tests differ from those of the failed code
                         (SECONDARY, behavioural definition; computed by the caller from
                         sandbox ``got_hash`` values)
"""

from __future__ import annotations

import ast
import difflib


class _Normalizer(ast.NodeTransformer):
    """Strip docstrings and rename local names to v0, v1, ... in order of first appearance."""

    def __init__(self, keep: set[str]):
        self.map: dict[str, str] = {}
        self.keep = keep

    def _rename(self, name: str) -> str:
        if name in self.keep:
            return name
        return self.map.setdefault(name, f"v{len(self.map)}")

    def visit_FunctionDef(self, node):
        node.body = [n for n in node.body if not (isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant)
                                                   and isinstance(n.value.value, str))] or [ast.Pass()]
        self.generic_visit(node)
        return node

    def visit_arg(self, node):
        node.arg = self._rename(node.arg)
        node.annotation = None
        return node

    def visit_Name(self, node):
        node.id = self._rename(node.id)
        return node


def _builtins() -> set[str]:
    import builtins

    return set(dir(builtins))


def token_sequence(code: str) -> list[str] | None:
    """Pre-order node-type / operator / constant sequence of the normalised AST (None if unparsable)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    # imports are not logic; keep module-level function names, builtins and imported modules intact
    keep = _builtins()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            keep.add(n.name)  # def names are kept so recursive calls stay consistent
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                keep.add((a.asname or a.name).split(".")[0])
    tree = _Normalizer(keep).visit(tree)
    toks: list[str] = []

    def walk(n):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            return
        toks.append(type(n).__name__)
        if isinstance(n, ast.Constant):
            toks.append(repr(n.value)[:20])
        elif isinstance(n, ast.Name):
            toks.append(n.id)
        elif isinstance(n, ast.arg):
            toks.append(n.arg)
        elif isinstance(n, ast.Attribute):
            toks.append("." + n.attr)
        for c in ast.iter_child_nodes(n):
            walk(c)

    walk(tree)
    return toks


def ast_distance(old_code: str, new_code: str) -> float | None:
    a, b = token_sequence(old_code), token_sequence(new_code)
    if a is None or b is None:
        return None
    if not a and not b:
        return 0.0
    return round(1.0 - difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 4)


def anchor_metrics(old_code: str, new_code: str, old_dev_hash: str, new_dev_hash: str, tau: float) -> dict:
    d = ast_distance(old_code, new_code)
    return {
        "ast_distance": d,
        # unparsable repair is counted as "changed" (it certainly is not the old logic)
        "anchor_break": True if d is None else d >= tau,
        "behavior_changed": old_dev_hash != new_dev_hash,
    }
