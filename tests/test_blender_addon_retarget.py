"""Transposition math, without Blender.

The add-on package imports ``bpy``, so the pure modules are loaded by path
instead of by package import — the same policy ``test_blender_addon_captures``
and ``test_blender_addon_picking`` follow. That keeps ``pytest`` runnable on a
machine with no Blender installed.
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from types import ModuleType

import pytest

_ADDON = Path(__file__).resolve().parents[1] / "blender_addon" / "aimation_transpose"


def _load(name: str) -> ModuleType:
    path = _ADDON / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"aimation_transpose_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


retarget = _load("retarget")


def quat(axis, degrees: float) -> tuple[float, float, float, float]:
    """A unit quaternion for ``degrees`` about ``axis``, matching mathutils."""
    length = math.sqrt(sum(component * component for component in axis))
    half = math.radians(degrees) / 2.0
    sine = math.sin(half) / length
    return (math.cos(half), *(component * sine for component in axis))


def assert_rigid(actual, expected, tolerance: float = 1e-9) -> None:
    for got, want in zip(actual.rotation, expected.rotation, strict=True):
        assert got == pytest.approx(want, abs=tolerance)
    for got, want in zip(actual.translation, expected.translation, strict=True):
        assert got == pytest.approx(want, abs=tolerance)


def test_identity_changes_nothing() -> None:
    assert retarget.identity() == retarget.Rigid((1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0))


def test_composition_is_the_hamilton_product() -> None:
    # 90 deg about Z, then 90 deg about X, is the well-known (0.5, 0.5, 0.5, 0.5).
    turned = retarget.compose(
        retarget.Rigid(quat((0, 0, 1), 90.0), (0.0, 0.0, 0.0)),
        retarget.Rigid(quat((1, 0, 0), 90.0), (0.0, 0.0, 0.0)),
    )

    assert turned.rotation == pytest.approx((0.5, 0.5, 0.5, 0.5), abs=1e-12)


def test_composition_rotates_the_right_translation() -> None:
    # A quarter turn about Z sends the right-hand offset +X to +Y.
    placed = retarget.compose(
        retarget.Rigid(quat((0, 0, 1), 90.0), (1.0, 2.0, 3.0)),
        retarget.Rigid(retarget.identity().rotation, (1.0, 0.0, 0.0)),
    )

    assert placed.translation == pytest.approx((1.0, 3.0, 3.0), abs=1e-12)


def test_inverse_undoes_a_transform() -> None:
    transform = retarget.Rigid(quat((0, 0, 1), 90.0), (1.0, 0.0, 0.0))

    undone = retarget.inverse(transform)

    assert_rigid(retarget.compose(transform, undone), retarget.identity())
    assert undone.translation == pytest.approx((0.0, 1.0, 0.0), abs=1e-12)


def test_offset_lands_the_source_rest_exactly_on_the_target_rest() -> None:
    # This is the identity a transposition is built on: at the capture's rest
    # pose the control must sit at ITS rest pose, whatever O turns out to be.
    source_rest = retarget.Rigid(quat((1, 0, 0), 90.0), (0.0, 0.0, 1.0))
    target_rest = retarget.Rigid(quat((0, 1, 0), -30.0), (5.0, 2.0, -1.0))

    placed = retarget.transfer(source_rest, retarget.offset(source_rest, target_rest))

    assert_rigid(placed, target_rest)


def test_offset_between_identical_rests_is_the_identity() -> None:
    rest = retarget.Rigid(quat((0, 0, 1), 12.0), (1.0, 2.0, 3.0))

    assert_rigid(retarget.offset(rest, rest), retarget.identity())


def test_forward_and_inverse_round_trip() -> None:
    source_rest = retarget.Rigid(quat((1, 0, 0), -90.0), (0.0, 0.0, 90.0))
    target_rest = retarget.Rigid(quat((0, 0, 1), 45.0), (0.0, 0.0, 140.0))
    rest_offset = retarget.offset(source_rest, target_rest)
    pose = retarget.Rigid(quat((0, 1, 0), 37.0), (3.0, -4.0, 5.0))

    placed = retarget.transfer(pose, rest_offset)
    back = retarget.restore(placed, rest_offset)

    assert_rigid(back, pose)


def test_restore_subtracts_the_offset_from_the_target_side() -> None:
    # S8 verbatim: S = T_pose · O⁻¹, never O⁻¹ · T_pose.
    rest_offset = retarget.Rigid(quat((0, 0, 1), 90.0), (0.0, 0.0, 0.0))
    target_pose = retarget.Rigid(quat((1, 0, 0), 90.0), (0.0, 0.0, 0.0))

    restored = retarget.restore(target_pose, rest_offset)

    assert_rigid(restored, retarget.compose(target_pose, retarget.inverse(rest_offset)))
    with pytest.raises(AssertionError):
        assert_rigid(
            restored, retarget.compose(retarget.inverse(rest_offset), target_pose)
        )


def test_the_captured_motion_left_multiplies_the_target_rest_pose() -> None:
    # The property the bake leans on: whatever the capture does relative to its
    # own rest pose, the control does relative to ITS rest pose. So a spin on
    # the source arrives as that same spin applied to the target's rest, which
    # is what lets a ROTATION link drop the position afterwards ("rotate in
    # place") without losing any of the capture's motion.
    source_rest = retarget.Rigid(quat((0, 0, 1), 40.0), (0.0, 0.0, 90.0))
    target_rest = retarget.Rigid(quat((1, 0, 0), -15.0), (1.0, 2.0, 3.0))
    rest_offset = retarget.offset(source_rest, target_rest)
    spin = retarget.Rigid(quat((0, 1, 0), 20.0), (0.0, 0.0, 0.0))

    placed = retarget.transfer(retarget.compose(spin, source_rest), rest_offset)

    assert_rigid(placed, retarget.compose(spin, target_rest))


@pytest.mark.parametrize(
    ("source_is_root", "target_has_ik", "expected"),
    [
        (False, False, "ROTATION"),
        (True, False, "POSITION"),
        (False, True, "FULL"),
        (True, True, "FULL"),
    ],
)
def test_mode_for(source_is_root: bool, target_has_ik: bool, expected: str) -> None:
    assert retarget.mode_for(source_is_root, target_has_ik) == expected


@pytest.mark.parametrize(
    ("mode", "rotation", "position"),
    [
        ("ROTATION", True, False),
        ("POSITION", False, True),
        ("FULL", True, True),
    ],
)
def test_mode_owns_its_channels(mode: str, rotation: bool, position: bool) -> None:
    assert retarget.wants_rotation(mode) is rotation
    assert retarget.wants_position(mode) is position


def test_modes_are_declared_for_the_property_that_uses_them() -> None:
    identifiers = [identifier for identifier, _label, _description in retarget.MODES]

    assert identifiers == ["ROTATION", "POSITION", "FULL"]


def test_keyed_frames_unions_sorts_and_rounds() -> None:
    # Blender's importer hands back times a hair under the integer frame.
    assert retarget.keyed_frames([10.0, 0.0, 9.999, 20.4, 10.0]) == (0, 10, 20)


def test_keyed_frames_keeps_negative_frames() -> None:
    assert retarget.keyed_frames([-5.0, 3.0]) == (-5, 3)


def test_keyed_frames_of_nothing_is_empty() -> None:
    assert retarget.keyed_frames([]) == ()


def test_normalize_refuses_a_directionless_quaternion() -> None:
    assert retarget.normalize((0.0, 0.0, 0.0, 0.0)) == (1.0, 0.0, 0.0, 0.0)
    assert retarget.normalize((2.0, 0.0, 0.0, 0.0)) == (1.0, 0.0, 0.0, 0.0)


def test_the_offset_preserves_motion_relative_to_each_rest() -> None:
    # S8's whole premise, held over any pose: what the capture does relative to
    # its own rest lands on the control relative to the control's rest. So the
    # return bake can subtract the same O and get the capture's pose back.
    source_rest = retarget.Rigid(quat((1, 0, 0), 90.0), (0.0, 0.0, 1.0))
    target_rest = retarget.Rigid(quat((0, 1, 0), -30.0), (5.0, 2.0, -1.0))
    rest_offset = retarget.offset(source_rest, target_rest)

    for angle in (0.0, 17.0, 90.0, -140.0):
        pose = retarget.compose(
            retarget.Rigid(quat((0, 1, 0), angle), (1.0, 2.0, 3.0)), source_rest
        )
        placed = retarget.transfer(pose, rest_offset)
        arrived = retarget.compose(placed, retarget.inverse(target_rest))
        wanted = retarget.compose(pose, retarget.inverse(source_rest))
        assert_rigid(arrived, wanted)


def test_keyed_frames_rounds_to_the_nearest_frame() -> None:
    # The importer hands back times a hair off the integer: 9.999 is frame 10.
    assert retarget.keyed_frames([9.4]) == (9,)
    assert retarget.keyed_frames([9.6]) == (10,)
    assert retarget.keyed_frames([7.0, 7.0, 7.0]) == (7,)
