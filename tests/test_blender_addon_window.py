"""The transposition add-on never opens a window of its own (L34).

The tool used to open a secondary window to show the capture skeleton in
isolation. The animator does not need it - their own 3D viewport draws the
capture while a mapping session runs - so the window, and every piece of
machinery behind it, was removed by user decision.

Two measured facts make a comeback expensive rather than merely untidy, and both
live on a real screen, where no headless test would catch them:

* ``Window.width``/``height``/``x``/``y`` are **read-only** and there is no
  resize operator, so a window cannot be sized from a script.
* ``bpy.data.screens.new`` and ``Screen.copy`` do not exist, so a second window
  cannot be given a private layout: ``Area`` objects belong to the ``Screen``,
  which means shading or ``region_3d`` changes made for a viewer rewrite the
  animator's own viewport.

So the guard is a ban, not a shape: no module of the add-on may open a window,
name the viewer API, or assign any ``Window`` property. Reading ``scene`` /
``view_layer`` is allowed - that is how the mapping modal checks it was started
in a viewport of the right scene.

This scan needs no Blender: it parses the sources.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_ADDON = Path(__file__).resolve().parents[1] / "blender_addon" / "aimation_transpose"

#: Names that only exist to drive a second window.
_VIEWER_NAMES = (
    "viewer_window",
    "open_window",
    "open_viewer",
    "window_new",
    "PREVIEW_SCENE",
    "frame_viewer",
    "tag_viewer_redraw",
)


def _module_sources() -> list[Path]:
    return sorted(_ADDON.glob("*.py"))


def _window_writes(tree: ast.Module) -> list[tuple[int, str]]:
    """Every ``<anything>.window.<prop> = ...``, with its line."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        for target in targets:
            if not isinstance(target, ast.Attribute):
                continue
            owner = target.value
            if isinstance(owner, ast.Attribute) and owner.attr == "window":
                found.append((node.lineno, target.attr))
    return found


@pytest.mark.parametrize("source", _module_sources(), ids=lambda path: path.name)
def test_no_viewer_machinery_is_left(source: Path) -> None:
    text = source.read_text(encoding="utf-8")
    offenders = [name for name in _VIEWER_NAMES if name in text]
    assert not offenders, (
        f"{source.name} still names {offenders} - the isolated viewer window was "
        "removed by user decision (L34); the capture is drawn in the animator's "
        "own viewport during a mapping session."
    )


@pytest.mark.parametrize("source", _module_sources(), ids=lambda path: path.name)
def test_no_module_writes_a_window_property(source: Path) -> None:
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    offenders = _window_writes(tree)
    assert not offenders, (
        f"{source.name} assigns Window.{offenders} - Window.width/height/x/y are "
        "read-only on 5.2.3 (measured: the first viewer attempt crashed exactly "
        "there), and a second window cannot have a private layout."
    )
