"""The return bake: the rig's edited animation, back on the production skeleton (S8).

The same link table runs backwards — first undo the rest offset in the rig's
armature space, then convert the result back to the capture's space::

    S_pose = convert⁻¹ · (T_pose · O⁻¹)

where the forward bake wrote ``T_pose = (convert · S_pose) · O``. ``O`` is
expressed in rig armature space, so converting ``T_pose`` before removing ``O``
is not equivalent when the armatures have different transforms. A control the
animator refined hands its motion back to the capture bone it was mapped to,
expressed in that bone's own rest frame, and the application gets the refined
animation in the space it authored.

The skeleton written is the **production** one: the bake never rebuilds it and
never moves it, so its names, its hierarchy and its ``Main`` root survive by
construction — the armature the capture was imported into is the armature that
receives the action.

Two consequences, both measured on Blender 5.2.3:

* The new Action retains the capture's previous curves for every channel the
  mapped links do not own. A rotation-only link cannot return rig-side
  translation, and an unmapped bone has no rig control; neither should silently
  erase the capture's original animation when the Action is replaced.
* The result stays **stepped** (``CONSTANT``). What leaves this tool is a set of
  golden poses, not a curve: the application's writer emits ``KeyAttrFlags``
  24836 and its reader takes the keyed frames as the poses. A smooth
  interpolation here would invent frames on the way out (``preview.make_stepped``).
* The add-on **cannot produce the ``.fbx`` itself, so it does not try.** Blender's
  exporter bakes unconditionally: with ``bake_anim=False`` it writes **no**
  animation at all — 0 ``AnimationCurve`` nodes for both a plain object and an
  armature — and with baking on it writes one key per frame (234 curves over
  frames 0-75 for a 9-key capture) or, at its default simplification, invents
  keys at 0, 3, 4, 7, 8. The application's own writer exists for exactly this and
  is what AGENTS.md names; the add-on's job ends at the baked skeleton.
"""

from collections import namedtuple

import bpy

from . import mapping, preview, props, retarget, transpose

__all__ = ["AIMATION_OT_return_bake", "bake", "problem"]

RETURNED_ACTION_MARKER = "aimation_transpose_returned"

#: One resolved link, read backwards: the capture bone to write (``target``), the
#: rig control whose sampled world matrix feeds it (``control``), and the forward
#: bake's own ``mode``/``rest_offset``, unchanged — only the direction of
#: composition is.
_Return = namedtuple(
    "_Return", "target control mode convert_inverse rest_offset depth"
)


def problem(owner) -> str:
    """Why the return bake cannot run, or ``""`` when it can (S9).

    Every reason is named before the button is pressed, exactly like the forward
    bake: an empty result would otherwise be indistinguishable from a broken one,
    and the panel is the only place the animator can read the answer.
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

    for item in owner.mapping_items:
        if item.kind != "BONE" or item.object != rig.name:
            continue
        # The likelier loss on this side is the *capture* bone: a link survives a
        # capture swap by name, and a skeleton that does not carry it would
        # otherwise be silently skipped (S9).
        bone = source.pose.bones.get(item.name)
        if bone is None:
            return f"{item.name} is not in the loaded capture"
        if rig.pose.bones.get(item.target_bone) is None:
            return f"{item.target_bone} is not in {rig.name}"
        # The forward bake refuses axis-angle on the *rig* control, because that
        # is where it writes; here the written bone is the capture's, so the
        # refusal has to be read from that side (S9).
        if retarget.wants_rotation(item.mode) and bone.rotation_mode == "AXIS_ANGLE":
            return f"{bone.name} uses axis-angle rotation; use quaternion or Euler"
    resolved = transpose.links(owner, source, rig)
    if not resolved:
        return "Every link points at a missing control"
    if not transpose.keyed_frames(rig):
        return f"{rig.name} carries no animation to return"
    return ""


def bake(owner) -> tuple[bool, str]:
    """Write the rig's keyed poses back onto the production skeleton (S8).

    Returns ``(ok, message)``; the message is what the panel shows. On any failure
    the capture's previous action is back in place, every pose bone is back at the
    basis it had before and the half-built action is gone (S9).
    """
    reason = problem(owner)
    if reason:
        return False, reason
    source = preview.source_armature()
    rig = owner.target_rig
    frames = transpose.keyed_frames(rig)
    resolved = _links(owner, source, rig)
    if not resolved:
        return False, "Every link points at a missing control"

    if owner.mapping_active:
        mapping.finish(owner)
    # The capture is written in its own scene, so any link into the animator's
    # scene has to go first: while both scenes evaluate it, their depsgraphs
    # fight over the same pose, and the action being built would be evaluated
    # against the frames this bake is sampling. ``show_result`` links it back when
    # the bake is done.
    preview.hide_capture(owner)
    saved = transpose.snapshot(source)
    previous = source.animation_data.action if source.animation_data else None
    try:
        fresh = _write(owner, source, rig, resolved, frames, saved["basis"])
    except Exception as error:  # noqa: BLE001 - any failure must roll back (S9)
        transpose.rollback(source, previous, saved)
        return False, f"Return bake failed: {error}"
    preview.show_result(owner)
    return (
        True,
        f"Returned {len(resolved)} bone(s) over {len(frames)} frame(s) "
        f"into '{fresh.name}'",
    )


# --------------------------------------------------------------------------- #
# Reading the rig
# --------------------------------------------------------------------------- #


def _links(owner, source, rig) -> list:
    """The forward table, read backwards, once per bake (S8).

    ``transpose.links`` already resolved the rows, the matrix between the two
    armatures and the link's constant offset, so this only inverts the direction
    and re-reads the depth from the bone that will actually be written: the
    forward bake writes parents first *on the rig*, and this one writes them
    first *on the capture*.
    """
    convert_inverse = source.matrix_world.inverted() @ rig.matrix_world
    resolved = []
    for link in transpose.links(owner, source, rig):
        target = source.pose.bones[link.source_bone]
        resolved.append(
            _Return(
                target=target,
                control=link.target.name,
                mode=link.mode,
                convert_inverse=convert_inverse,
                rest_offset=link.rest_offset,
                depth=transpose.depth(target),
            )
        )
    return resolved


# --------------------------------------------------------------------------- #
# Writing the production skeleton
# --------------------------------------------------------------------------- #


def _bags(action) -> list:
    """Every channelbag of a slotted action (5.2 has no ``action.fcurves``)."""
    bags = []
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is not None:
                    bags.append(bag)
    return bags


def _carry(previous, fresh, owned) -> None:
    """Give ``fresh`` every curve of ``previous`` the links do not own (S8).

    The return bake *edits* the capture's animation; it does not replace it. A
    rotation link has no translation channel on the rig side to read, and a bone
    with no link is not driven at all, so a bake that keys only what its links
    own silently deletes captured data the rig never held. Measured on the real
    capture `jace_prores_6s.fbx`: the pelvis height (up to 3.9 cm of hip travel)
    and the root displacement went missing, and the take still played — as a
    different performance, with the legs and the torso off by exactly the amount
    the animator had captured.
    """
    bags = _bags(fresh)
    if previous is None or not bags:
        return
    target = bags[0]
    for fcurve in (curve for bag in _bags(previous) for curve in bag.fcurves):
        if fcurve.data_path in owned:
            continue
        copied = target.fcurves.new(
            fcurve.data_path,
            index=fcurve.array_index,
            group_name="",
        )
        copied.keyframe_points.add(len(fcurve.keyframe_points))
        for source, point in zip(
            fcurve.keyframe_points, copied.keyframe_points, strict=True
        ):
            point.co = (source.co[0], source.co[1])


def _write(owner, source, rig, links, frames, before) -> object:
    """Key every owned channel at every frame the rig keys; return the action.

    The rig is sampled **per frame into plain matrices before any capture bone is
    touched**, the same discipline the forward bake uses: the two armatures are
    in different scenes, and interleaving their evaluations makes one read the
    other's half-written state.
    """
    capture = preview.capture_scene()
    playhead = owner.frame_current
    pose_position = rig.data.pose_position
    source.animation_data_create()
    previous = source.animation_data.action
    # Detaching first lets ``keyframe_insert`` build the action *and* its slot; a
    # hand-made action has no channelbag until something keys into it.
    source.animation_data.action = None
    if previous is not None:
        previous.use_fake_user = True

    ordered = sorted(links, key=lambda link: link.depth)
    try:
        # A rig left in bind pose would sample rest matrices for every control and
        # return a frozen skeleton without saying so; the animator's playhead is
        # put back the same way, because sampling is not a scrub.
        rig.data.pose_position = "POSE"
        for frame in frames:
            owner.frame_set(frame)
            owner.view_layers[0].update()
            poses = {bone.name: bone.matrix.copy() for bone in rig.pose.bones}
            level = None
            for link in ordered:
                if level is not None and link.depth != level:
                    # Parents first: a child's setter is solved against the
                    # parent's evaluated pose, so the parent must be final.
                    capture.view_layers[0].update()
                level = link.depth
                _place(link, poses[link.control])
            capture.view_layers[0].update()
            for link in ordered:
                transpose.key_channels(link.target, link.mode, frame)
    finally:
        rig.data.pose_position = pose_position
        # Assigned, never ``frame_set``: no handler runs on the way back.
        owner.frame_current = playhead

    fresh = source.animation_data.action
    if fresh is None:
        raise RuntimeError("Blender created no action for the return bake")
    _carry(
        previous,
        fresh,
        {
            path
            for link in links
            for path in transpose.channel_paths(link.target, link.mode)
        },
    )
    fresh.name = f"{source.name} Returned"
    fresh[RETURNED_ACTION_MARKER] = True
    preview.make_stepped(fresh)
    transpose.prune(source, links, before)
    return fresh


def _place(link, control_matrix) -> None:
    """Put one capture bone where the rig control it is linked to now sits (S8).

    The forward bake's composition, inverted::

        A = T_pose · O⁻¹        # the rig pose, back in the rig's own space
        S = convert⁻¹ · A       # and back in the production skeleton's space

    The order is the whole point, and it is not cosmetic. ``O`` was built in the
    rig's armature space (``transpose.links``), so it can only be subtracted
    there; ``convert`` carries the two armatures' relative scale (the capture is
    imported at 0.01 and a production rig sits at 1), so it has to be applied to
    the finished transform. Converting first and composing afterwards leaves the
    ``O⁻¹`` term unscaled while the pose term is scaled — measured on the real
    capture `jace_prores_6s.fbx`, that put every returned bone a whole body
    length away from where it was captured, while rotations still came out
    exact, which is why a rotation-only round-trip check never saw it.

    ``control_matrix`` is the rig control's armature-space matrix, which is the
    same space ``transpose._place`` writes into, so no world transform enters
    either direction.
    """
    placed = transpose.to_matrix(
        transpose.to_rigid(
            link.convert_inverse
            @ transpose.to_matrix(
                retarget.restore(
                    transpose.to_rigid(control_matrix), link.rest_offset
                )
            )
        )
    )
    link.target.matrix = placed
    if not retarget.wants_position(link.mode):
        # "Rotate in place", the same rule the forward bake applies: a ROTATION
        # link carries only the control's rotation, so the capture bone's head
        # stays where its own parent puts it instead of following the control's
        # translation (which belongs to whatever drives the rig's position).
        basis = link.target.matrix_basis.copy()
        basis.translation = (0.0, 0.0, 0.0)
        link.target.matrix_basis = basis


# --------------------------------------------------------------------------- #
# Operator
# --------------------------------------------------------------------------- #


class AIMATION_OT_return_bake(bpy.types.Operator):
    """Bake the rig's edited animation back onto the production skeleton (S8)."""

    bl_idname = "aimation.return_bake"
    bl_label = "Return"
    bl_description = (
        "Write the mapped controls' keyed poses back onto the capture bones, only "
        "on the frames the rig itself keys"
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
    bpy.utils.register_class(AIMATION_OT_return_bake)


def unregister() -> None:
    bpy.utils.unregister_class(AIMATION_OT_return_bake)
