"""A layout's ``operator_context`` is shared with its root layout.

Measured on Blender 5.2.3: setting ``remove_column.operator_context =
"EXEC_REGION_WIN"`` inside ``AIMATION_PT_transpose.draw`` also flipped the
panel's root layout and every sibling row built afterwards to
``EXEC_REGION_WIN``. The ``Export FBX`` button therefore inherited EXEC, so a
click ran ``execute`` with an empty ``filepath`` - showing only the panel's
"Choose an FBX output path" message and never opening the file dialog (L44).

The guard is static, like the layout-width scan: the add-on must not assign
``EXEC_REGION_WIN`` to a layout, and the export button's layout must pin
``INVOKE_REGION_WIN`` before adding its operator.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_ADDON = Path(__file__).resolve().parents[1] / "blender_addon" / "aimation_transpose"


def _module_sources() -> list[Path]:
    return sorted(_ADDON.glob("*.py"))


def _context_assignments(tree: ast.Module) -> list[tuple[int, str]]:
    """Every ``something.operator_context = "...<string>..."``, with its line."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for target in targets:
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "operator_context"
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                found.append((node.lineno, node.value.value))
    return found


@pytest.mark.parametrize("source", _module_sources(), ids=lambda path: path.name)
def test_no_layout_uses_exec_region_win(source: Path) -> None:
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    offenders = [
        (line, context)
        for line, context in _context_assignments(tree)
        if context == "EXEC_REGION_WIN"
    ]
    assert not offenders, (
        f"{source.name} sets operator_context to EXEC_REGION_WIN at {offenders} - "
        "on Blender 5.2.3 that also flips the root layout and later sibling rows, "
        "so buttons that need invoke (Export FBX's file dialog) silently run "
        "execute instead (L44)."
    )


def _export_button_receiver(tree: ast.Module) -> tuple[ast.FunctionDef, str, int]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        for call in ast.walk(node):
            if not isinstance(call, ast.Call) or not call.args:
                continue
            first = call.args[0]
            if not isinstance(first, ast.Constant) or first.value != "aimation.export_fbx":
                continue
            func = call.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "operator"
                and isinstance(func.value, ast.Name)
            ):
                return node, func.value.id, call.lineno
    raise AssertionError("ui.py no longer adds an aimation.export_fbx operator button")


def test_export_button_pins_invoke_context() -> None:
    source = _ADDON / "ui.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    function, receiver, call_line = _export_button_receiver(tree)
    pinned = False
    for node in ast.walk(function):
        if not isinstance(node, ast.Assign) or node.lineno >= call_line:
            continue
        if (
            isinstance(node.value, ast.Constant)
            and node.value.value == "INVOKE_REGION_WIN"
        ):
            for target in node.targets:
                if (
                    isinstance(target, ast.Attribute)
                    and target.attr == "operator_context"
                    and isinstance(target.value, ast.Name)
                    and target.value.id == receiver
                ):
                    pinned = True
    assert pinned, (
        "the Export FBX button must set "
        f"{receiver}.operator_context = 'INVOKE_REGION_WIN' before adding its "
        "operator, or the shared layout context can run execute without a "
        "filepath and never show the dialog (L44)."
    )
