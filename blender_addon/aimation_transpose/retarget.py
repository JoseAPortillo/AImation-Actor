"""Transposition math: the constant rest offset and the frames a bake writes (S5, S6, S8).

The formulas are the spec's, verbatim::

    O      = R_source_rest⁻¹ · R_target_rest     # constant for the link
    T_pose = S_pose · O                          # forward bake (S5)
    S_pose = T_pose · O⁻¹                        # return bake (S8)

`O` is what makes the transfer rig-agnostic: it carries the difference between
the capture's rest pose and the rig's, so the capture's *motion* lands on the
control whatever the two skeletons' bind orientations happen to be. Composing
with it is the whole operation — the source's rest pose lands exactly on the
target's rest pose, which is the identity a transposition is built on.

Everything here is plain Python: no ``bpy``, no ``mathutils``, no numpy. The
repository's pytest run covers it without a Blender install, the same policy
``picking`` and ``captures`` follow.
"""

# NOTE: no ``from __future__ import annotations`` here, and that is load-bearing
# for testing rather than for Blender. This module is loaded by PATH by
# ``tests/test_blender_addon_retarget.py`` (the package's ``__init__`` imports
# ``bpy``), and a path-loaded module is not in ``sys.modules``. ``dataclass``
# resolves ``KW_ONLY`` through ``sys.modules[cls.__module__]`` whenever the
# annotations are strings, so the postponed form raises
# ``AttributeError: 'NoneType' object has no attribute '__dict__'`` at import
# time. Every annotation here is runtime-evaluable anyway.

from collections.abc import Iterable
from dataclasses import dataclass

__all__ = [
    "MODES",
    "Rigid",
    "compose",
    "identity",
    "inverse",
    "keyed_frames",
    "mode_for",
    "normalize",
    "offset",
    "restore",
    "transfer",
    "wants_position",
    "wants_rotation",
]

#: The three link modes (S6). Declared in the shape an RNA ``EnumProperty``
#: wants, so the panel and the property share one definition.
MODES = (
    ("ROTATION", "Rotation", "Drive the control's rotation only: FK chains"),
    ("POSITION", "Position", "Drive the control's position only: the captured root motion"),
    ("FULL", "Full", "Drive both: IK targets and controls that carry a translation"),
)

_QUATERNION_ZERO = (0.0, 0.0, 0.0)


@dataclass(frozen=True)
class Rigid:
    """A rigid transform: rotation quaternion ``(w, x, y, z)`` plus translation.

    Rotation acts about the armature-space origin and then the translation is
    added — the same order ``mathutils.Matrix`` uses, so a Blender matrix drops
    straight into these values and back.
    """

    rotation: tuple[float, float, float, float]
    translation: tuple[float, float, float]


def identity() -> Rigid:
    """The transform that changes nothing."""
    return Rigid((1.0, 0.0, 0.0, 0.0), _QUATERNION_ZERO)


def normalize(quaternion) -> tuple[float, float, float, float]:
    """A unit quaternion, or the identity when the input has no direction.

    A zero quaternion is not a rotation and must never be scaled: returning the
    identity keeps a degenerate rig from producing ``nan`` poses.
    """
    w, x, y, z = (float(value) for value in quaternion)
    length = (w * w + x * x + y * y + z * z) ** 0.5
    if length == 0.0:
        return (1.0, 0.0, 0.0, 0.0)
    return (w / length, x / length, y / length, z / length)


def compose(left: Rigid, right: Rigid) -> Rigid:
    """``left · right``: ``right`` applied first, then ``left``."""
    return Rigid(
        normalize(_multiply(left.rotation, right.rotation)),
        _add(_rotate(left.rotation, right.translation), left.translation),
    )


def inverse(transform: Rigid) -> Rigid:
    """The transform that undoes ``transform``."""
    conjugate = _conjugate(normalize(transform.rotation))
    return Rigid(conjugate, _scale(_rotate(conjugate, transform.translation), -1.0))


def offset(source_rest: Rigid, target_rest: Rigid) -> Rigid:
    """``O = R_source_rest⁻¹ · R_target_rest`` — the link's constant offset."""
    return compose(inverse(source_rest), target_rest)


def transfer(source_pose: Rigid, rest_offset: Rigid) -> Rigid:
    """``T_pose = S_pose · O`` — the capture's pose, expressed on the control."""
    return compose(source_pose, rest_offset)


def restore(target_pose: Rigid, rest_offset: Rigid) -> Rigid:
    """``S_pose = T_pose · O⁻¹`` — the rig's edited pose, back on the capture."""
    return compose(target_pose, inverse(rest_offset))


def mode_for(source_is_root: bool, target_has_ik: bool) -> str:
    """Which parts of the transform a new link should drive (S6).

    An IK target needs the full transform: its position is what the chain
    reaches for, and its rotation orients it. A root control carries the
    captured displacement, which is the whole reason root motion survives a
    capture at all — but its rotation is the animator's world control, so it
    stays out of the transfer. Everything else is plain FK.
    """
    if target_has_ik:
        return "FULL"
    if source_is_root:
        return "POSITION"
    return "ROTATION"


def wants_rotation(mode: str) -> bool:
    """Whether ``mode`` writes rotation keys."""
    return mode in ("ROTATION", "FULL")


def wants_position(mode: str) -> bool:
    """Whether ``mode`` writes location keys."""
    return mode in ("POSITION", "FULL")


def keyed_frames(times: Iterable[float]) -> tuple[int, ...]:
    """The bake's frames: every frame the source actually keys, once, in order.

    A bake writes keys *only* where the capture has them (S5), so the gaps stay
    gaps and the animator's sparse layout survives the transfer. Blender's
    importer returns times that are a hair off the integer frame, so each one is
    rounded rather than truncated: ``9.999`` is frame 10, not frame 9.
    """
    return tuple(sorted({int(round(float(time))) for time in times}))


# --------------------------------------------------------------------------- #
# Quaternion primitives
# --------------------------------------------------------------------------- #


def _multiply(
    left: tuple[float, float, float, float], right: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """Hamilton product, matching ``mathutils.Quaternion.__matmul__``."""
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return (
        lw * rw - lx * rx - ly * ry - lz * rz,
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
    )


def _conjugate(
    quaternion: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    w, x, y, z = quaternion
    return (w, -x, -y, -z)


def _rotate(
    quaternion: tuple[float, float, float, float], vector: tuple[float, float, float]
) -> tuple[float, float, float]:
    """``q · v · q⁻¹``, i.e. ``vector`` turned by ``quaternion``."""
    turned = _multiply(_multiply(quaternion, (0.0, *vector)), _conjugate(quaternion))
    return (turned[1], turned[2], turned[3])


def _add(
    left: tuple[float, float, float], right: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (left[0] + right[0], left[1] + right[1], left[2] + right[2])


def _scale(vector: tuple[float, float, float], factor: float) -> tuple[float, float, float]:
    return (vector[0] * factor, vector[1] * factor, vector[2] * factor)
