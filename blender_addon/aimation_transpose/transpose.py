"""The bake: the capture's motion, keyed onto the animator's rig (S5, S6, S9).

One formula per bone per keyed frame, and ``retarget`` holds the math::

    T_pose = S_pose · (R_source_rest⁻¹ · R_target_rest)

so the capture's rest pose lands exactly on the rig's rest pose and the captured
motion arrives as that same motion relative to the rig's own bind. Two measured
Blender facts shape the implementation:

* ``PoseBone.matrix`` is the authoritative way to place a bone. The setter
  resolves the basis through the parent's *evaluated* pose and round-trips
  exactly under every ``inherit_scale`` mode and with ``use_inherit_rotation``
  off (measured on 5.2.3). Bone scale is never written: ``pb.scale`` stays 1.0
  in every one of those cases, so not keying it is safe.
* Writing a bone does not refresh the pose: ``view_layers[0].update()`` does.
  The **first** read of a scene that is not the active one comes back one
  evaluation stale, so the bake primes that read and then updates once per
  hierarchy level, parents before children.

The capture's pose is read once per frame into plain matrices before any target
bone is touched, which keeps the two scenes' evaluations from interleaving.
"""

from collections import namedtuple

import bpy
from mathutils import Quaternion

from . import mapping, preview, props, retarget

__all__ = [
    "AIMATION_OT_transpose",
    "Link",
    "bake",
    "depth",
    "key_channels",
    "keyed_frames",
    "links",
    "problem",
    "prune",
    "rollback",
    "snapshot",
    "to_matrix",
    "to_rigid",
]

#: One resolved link, flattened out of the scene collection for the bake loop.
#:
#: ``restore``'s module (the return bake) resolves the same rows through
#: :func:`links` and only reads the link backwards, so this shape is shared: it
#: is the table S8 runs in both directions.
Link = namedtuple("Link", "source_bone target mode convert rest_offset depth")


def problem(owner) -> str:
    """Why the bake cannot run, or ``""`` when it can (S9).

    Every reason is named before the button is pressed. An empty bake would
    otherwise be indistinguishable from a broken one, and the panel is the only
    place the animator can read the answer.
    """
    if owner is None:
        return "No scene is available in this context"
    source = preview.source_armature()
    if source is None:
        return "No capture is loaded"
    rig = getattr(owner, "target_rig", None)
    if rig is None:
        return "Pick a target rig first"
    if rig.type != "ARMATURE":
        return f"{rig.name} is not an armature"
    if not len(owner.mapping_items):
        return "Map at least one capture bone first"

    bones = [item for item in owner.mapping_items if item.kind == "BONE"]
    if not bones:
        return "Every link points at an empty object; the bake drives pose bones"
    live = []
    for item in bones:
        target = _pose_bone(item)
        if target is not None:
            live.append((item, target))
    if not live:
        return "Every link points at a missing control"

    for item, target in live:
        # A link can outlive the rig it was made on: the panel would claim one
        # rig while the keys went to another, which is the worst kind of silent.
        if item.object != rig.name:
            return f"{item.name} points at {item.object}, not at {rig.name}"
        if item.name not in source.pose.bones:
            return f"{item.name} is not in the loaded capture"
        # Axis-angle has no keyable property on the path the bake writes, so the
        # channel would be keyed into nothing (measured: rotation_mode drives
        # which channel the pose reads).
        if retarget.wants_rotation(item.mode) and target.rotation_mode == "AXIS_ANGLE":
            return f"{target.name} uses axis-angle rotation; use quaternion or Euler"
    driven = {}
    for item, target in live:
        other = driven.get(target.name)
        if other is not None:
            return f"{item.name} and {other} both drive {target.name}"
        driven[target.name] = item.name
    return ""


def keyed_frames(source) -> tuple[int, ...]:
    """Every frame the capture keys, in order (S5).

    The imported action is read through its layers, strips and channelbags
    rather than ``action.fcurves``: Blender 5.2 keeps slotted-action curves
    there, and the legacy accessor reports none of them.
    """
    data = getattr(source, "animation_data", None)
    action = None if data is None else data.action
    if action is None:
        return ()
    times = []
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    times.extend(point.co[0] for point in fcurve.keyframe_points)
    return retarget.keyed_frames(times)


def bake(owner) -> tuple[bool, str]:
    """Write the capture's keyed poses onto the rig as a new action (S5).

    Returns ``(ok, message)``; the message is what the panel shows. On any
    failure the previous action is back in place, every pose bone is back at the
    basis it had before, and the half-built action is gone — S9 forbids leaving
    a state the animator has to clean up by hand.
    """
    reason = problem(owner)
    if reason:
        return False, reason
    source = preview.source_armature()
    rig = owner.target_rig
    frames = keyed_frames(source)
    if not frames:
        return False, "The loaded capture has no keyframes"
    resolved = links(owner, source, rig)
    if not resolved:
        return False, "Every link points at a missing control"

    if owner.mapping_active:
        mapping.finish(owner)
    # The capture is sampled in its own scene; if a link into the animator's
    # scene survived a session (or a file saved mid-session), it has to go first
    # or sampling would drag their playhead and re-evaluate their rig.
    preview.hide_capture(owner)
    saved = snapshot(rig)
    previous = rig.animation_data.action if rig.animation_data else None
    # ``hide_capture`` just ended the session and put the capture back in POSE.
    # That is the mode sampling needs: REST returns rest matrices for every bone,
    # so a capture left in bind pose would bake a frozen skeleton without saying
    # so. Nothing restores REST afterwards — outside a session bind pose does not
    # exist any more (L34).
    try:
        fresh = _write(owner, source, rig, resolved, frames, saved["basis"])
    except Exception as error:  # noqa: BLE001 - any failure must roll back (S9)
        rollback(rig, previous, saved)
        return False, f"Bake failed: {error}"
    return (
        True,
        f"Transposed {len(resolved)} bone(s) over {len(frames)} frame(s) "
        f"into '{fresh.name}'",
    )


# --------------------------------------------------------------------------- #
# Reading the capture
# --------------------------------------------------------------------------- #


def links(owner, source, rig) -> list:
    """Resolve every BONE link against the two armatures, once per bake (S8).

    Both directions of the transfer read this one table: the forward bake writes
    each link's ``target``, the return bake writes the capture bone its
    ``source_bone`` names, and ``convert``/``rest_offset`` are the same values
    either way — ``O`` only depends on the two rest poses.
    """
    convert = rig.matrix_world.inverted() @ source.matrix_world
    resolved = []
    for item in owner.mapping_items:
        if item.kind != "BONE" or item.object != rig.name:
            continue
        target = rig.pose.bones.get(item.target_bone)
        source_bone = source.pose.bones.get(item.name)
        if target is None or source_bone is None:
            continue
        resolved.append(
            Link(
                source_bone=source_bone.name,
                target=target,
                mode=item.mode,
                convert=convert,
                # The offset is constant for the link, so it is computed once:
                # it only depends on the two rest poses (S5).
                rest_offset=retarget.offset(
                    to_rigid(convert @ source_bone.bone.matrix_local),
                    to_rigid(target.bone.matrix_local),
                ),
                depth=depth(target),
            )
        )
    return resolved


def depth(pose_bone) -> int:
    """How many parents ``pose_bone`` has; a bake writes level by level."""
    count = 0
    parent = pose_bone.parent
    while parent is not None:
        count += 1
        parent = parent.parent
    return count


def _pose_bone(item):
    """The pose bone a link points at, or ``None`` when it no longer exists."""
    target = bpy.data.objects.get(item.object)
    if target is None or target.type != "ARMATURE":
        return None
    return target.pose.bones.get(item.target_bone)


def to_rigid(matrix) -> retarget.Rigid:
    """A Blender matrix as the pure module's rigid transform."""
    quaternion = matrix.to_quaternion()
    return retarget.Rigid(
        (quaternion.w, quaternion.x, quaternion.y, quaternion.z),
        tuple(matrix.to_translation()),
    )


def to_matrix(transform: retarget.Rigid):
    """A pure rigid transform as a Blender matrix."""
    w, x, y, z = transform.rotation
    matrix = Quaternion((w, x, y, z)).to_matrix().to_4x4()
    matrix.translation = transform.translation
    return matrix


# --------------------------------------------------------------------------- #
# Writing the rig
# --------------------------------------------------------------------------- #


def _write(owner, source, rig, links, frames, before) -> object:
    """Key every owned channel at every capture frame; return the new action."""
    scene = preview.capture_scene()
    rig.animation_data_create()
    previous = rig.animation_data.action
    # Detaching first lets ``keyframe_insert`` build the action *and* its slot.
    # A hand-made action has no channelbag until something keys into it, so
    # assigning one up front is a documented way to end up holding nothing.
    rig.animation_data.action = None
    if previous is not None:
        previous.use_fake_user = True

    ordered = sorted(links, key=lambda link: link.depth)
    # One throwaway evaluation consumes the stale first read of a non-active
    # scene (measured: only that read lags; every later one is exact).
    _show(scene, frames[0])
    for frame in frames:
        _show(scene, frame)
        poses = {bone.name: bone.matrix.copy() for bone in source.pose.bones}
        owner.view_layers[0].update()
        level = None
        for link in ordered:
            if level is not None and link.depth != level:
                # Parents first: a child's setter is solved against the
                # parent's evaluated pose, so the parent must be final.
                owner.view_layers[0].update()
            level = link.depth
            _place(link, poses[link.source_bone])
        owner.view_layers[0].update()
        for link in ordered:
            key_channels(link.target, link.mode, frame)

    fresh = rig.animation_data.action
    if fresh is None:
        raise RuntimeError("Blender created no action for the bake")
    fresh.name = f"{rig.name} Transposed"
    _bezier(fresh)
    prune(rig, links, before)
    return fresh


def _show(scene, frame: int) -> None:
    """Evaluate the capture's scene at ``frame``, whether or not it is active."""
    scene.frame_set(frame)
    scene.view_layers[0].update()


def _place(link, source_matrix) -> None:
    """Put one bone's world pose where the capture says it goes."""
    placed = to_matrix(
        retarget.transfer(
            to_rigid(link.convert @ source_matrix), link.rest_offset
        )
    )
    link.target.matrix = placed
    if not retarget.wants_position(link.mode):
        # "Rotate in place": dropping the basis translation keeps the world
        # rotation and returns the head to where its parent puts it, so an FK
        # link never drags a control off its own chain (measured: 0.0° drift).
        basis = link.target.matrix_basis.copy()
        basis.translation = (0.0, 0.0, 0.0)
        link.target.matrix_basis = basis


def channel_paths(target, mode: str) -> tuple[str, ...]:
    """The ``data_path``s ``mode`` owns on ``target`` (S6).

    ``key_channels`` writes exactly these, and the return bake has to know them
    to leave everything else alone, so the list lives here once instead of being
    spelled out twice and drifting.
    """
    names = []
    if retarget.wants_rotation(mode):
        names.append(
            "rotation_quaternion"
            if target.rotation_mode == "QUATERNION"
            else "rotation_euler"
        )
    if retarget.wants_position(mode):
        names.append("location")
    return tuple(f'pose.bones["{target.name}"].{name}' for name in names)


def key_channels(target, mode: str, frame: int) -> None:
    """Key only the channels ``mode`` owns (S6).

    Both directions of the transfer share this: a mode says which parts of a
    transform the link carries, and that is not a property of the direction.
    Axis-angle has no keyable channel on this path, which is why ``problem``
    refuses it before either bake runs.
    """
    for path in channel_paths(target, mode):
        target.keyframe_insert(path.rsplit(".", 1)[1], frame=frame)


def _bezier(action) -> None:
    """Force BEZIER on every key: S5 names the interpolation, not a default.

    ``FCurve.interpolation`` does not exist in 5.2.3; interpolation lives on
    each keyframe point (measured).
    """
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    for point in fcurve.keyframe_points:
                        point.interpolation = "BEZIER"


# --------------------------------------------------------------------------- #
# Putting back what the bake did not own
# --------------------------------------------------------------------------- #


def snapshot(rig) -> dict:
    """The armature's pose, as it was before the bake."""
    return {
        "basis": {bone.name: bone.matrix_basis.copy() for bone in rig.pose.bones},
    }


def prune(rig, links, before: dict) -> None:
    """Restore every channel the bake did not own (S5, S9).

    A bake *replaces* the armature's action, so an unkeyed channel would
    otherwise freeze at whatever the last baked frame left in it. Restoring the
    pre-bake value is what makes "unmapped bones are untouched" mean untouched at
    the value level instead of merely "unkeyed". Both directions of the transfer
    call this with their own ``links``: the forward bake's ``target`` is a rig
    control, the return bake's is a capture bone, and the rule is the same.
    """
    owned = {link.target.name: link.mode for link in links}
    for bone in rig.pose.bones:
        saved = before.get(bone.name)
        if saved is None:
            continue
        mode = owned.get(bone.name)
        if mode is None:
            bone.matrix_basis = saved
            continue
        if not retarget.wants_rotation(mode):
            _restore_rotation(bone, saved)
        if not retarget.wants_position(mode):
            bone.location = saved.to_translation()
        bone.scale = saved.to_scale()


def _restore_rotation(bone, basis) -> None:
    """Put back the rotation ``basis`` carried, in whatever mode the bone reads.

    Axis-angle has no Euler order, so ``to_euler`` raises on it (measured:
    ``Matrix.to_euler(): invalid euler order 'AXIS_ANGLE'``). A POSITION link
    never keys rotation but still has to restore it, and a rig may well own an
    axis-angle control, so this mode is written through its own property rather
    than refused.
    """
    if bone.rotation_mode == "QUATERNION":
        bone.rotation_quaternion = basis.to_quaternion()
    elif bone.rotation_mode == "AXIS_ANGLE":
        quaternion = basis.to_quaternion()
        bone.rotation_axis_angle = (quaternion.angle, *quaternion.axis)
    else:
        bone.rotation_euler = basis.to_euler(bone.rotation_mode)


def rollback(rig, previous, saved) -> None:
    """Undo a failed bake completely: action, pose, and the half-built action.

    The half-built action is read back *from the armature* rather than passed
    in: ``_write`` builds it with ``keyframe_insert``, so a raise inside leaves it
    attached while the caller's own variable is still unset — the one piece of
    state a rollback misses if it only trusts its argument.
    """
    data = rig.animation_data
    half_built = None if data is None else data.action
    if data is not None:
        data.action = previous
    for bone in rig.pose.bones:
        before = saved["basis"].get(bone.name)
        if before is not None:
            bone.matrix_basis = before
    if half_built is not None and half_built is not previous and not half_built.users:
        bpy.data.actions.remove(half_built)


# --------------------------------------------------------------------------- #
# Operator
# --------------------------------------------------------------------------- #


class AIMATION_OT_transpose(bpy.types.Operator):
    """Bake the mapped capture poses onto the rig as a new action (S5)."""

    bl_idname = "aimation.transpose"
    bl_label = "Transpose"
    bl_description = (
        "Key the capture's poses onto the mapped controls, only on the frames "
        "the capture itself keys"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        ok, message = bake(scene)
        props.report(scene, message)
        self.report({"INFO"} if ok else {"WARNING"}, message)
        return {"FINISHED"} if ok else {"CANCELLED"}


def register() -> None:
    bpy.utils.register_class(AIMATION_OT_transpose)


def unregister() -> None:
    bpy.utils.unregister_class(AIMATION_OT_transpose)
