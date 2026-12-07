"""Regression tests for desktop/linux/awnix-dictate closure scope & paste injection."""
from __future__ import annotations

import ast
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parents[1]
DICTATE_PATH = LINUX_DIR / "awnix-dictate"


def test_run_dictate_ui_nested_functions_do_not_rebind_target_class():
    src = DICTATE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(DICTATE_PATH))

    run_ui = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_run_dictate_ui"),
        None,
    )
    assert run_ui is not None, "_run_dictate_ui not found"

    # Every nested function inside _run_dictate_ui that reads `target_class` must NOT
    # assign to `target_class` without `nonlocal` (which previously caused UnboundLocalError).
    for node in ast.walk(run_ui):
        if node is run_ui or not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nonlocals = set()
        assigned = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Nonlocal):
                nonlocals.update(sub.names)
            elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                assigned.add(sub.id)
        if "target_class" in assigned:
            assert "target_class" in nonlocals, (
                f"Nested function {node.name} assigns target_class without nonlocal!"
            )


def test_inject_text_uses_lowercase_v_and_mime_preserving_restore():
    src = DICTATE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(DICTATE_PATH))
    inject_fn = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_inject_text"),
        None,
    )
    assert inject_fn is not None
    fn_src = ast.get_source_segment(src, inject_fn) or ""
    assert '"--type"' in fn_src or "'--type'" in fn_src
    assert '"v"' in fn_src or "'v'" in fn_src
    assert '"V"' not in fn_src
