"""A panel cannot be widened from inside its own ``draw``.

``UILayout.ui_units_x`` reads as "make this layout this wide", and that reading is
wrong: its own description is *"Fixed size along the X for items in this
(sub)layout"*. In a ``draw`` it forces the size of **every item** the layout
builds, so a value wider than the sidebar shreds the panel - clipped labels,
cramped columns, and a layout tall enough to scroll - while every Python-side
check stays green. That was the broken transposition sidebar in L33.

So the guard is a ban, not a shape: the add-on must never set ``ui_units_x`` or
``ui_units_y`` on a layout. Column widths come from ``layout.split(factor=...)``,
which divides the width the region actually has. A control that needs its own
room belongs in its own box, not in a forced width.

This scan needs no Blender: it parses the sources and reports any assignment to
one of those two attributes.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_ADDON = Path(__file__).resolve().parents[1] / "blender_addon" / "aimation_transpose"

_FORBIDDEN = ("ui_units_x", "ui_units_y")


def _module_sources() -> list[Path]:
    return sorted(_ADDON.glob("*.py"))


def _forced_width_assignments(tree: ast.Module) -> list[tuple[int, str]]:
    """Every ``something.ui_units_x = ...`` / ``ui_units_y``, with its line."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Attribute) and target.attr in _FORBIDDEN:
                found.append((node.lineno, target.attr))
    return found


@pytest.mark.parametrize("source", _module_sources(), ids=lambda path: path.name)
def test_no_layout_forces_item_width(source: Path) -> None:
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    offenders = _forced_width_assignments(tree)
    assert not offenders, (
        f"{source.name} sets {offenders} - ui_units_x/ui_units_y force the size of "
        "every item in the layout, not the panel's width, and they break the "
        "sidebar (L33). Use layout.split(factor=...) instead."
    )
