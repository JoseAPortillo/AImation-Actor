"""The capture's own scene, and the armature that lives in it (S1, S4).

The tool owns no window. The capture is imported into a scene of its own
(``props.CAPTURE_SCENE``) that is **never displayed**: that scene exists because
the bake has to evaluate the capture on its own frames, at its own rate, without
moving the animator's playhead or re-evaluating their rig (``transpose._write``).
A mapping session borrows the armature instead of the scene — it is linked *in
addition* into the animator's scene, so both skeletons are drawn in the viewport
the animator already works in and the mapping modal sees their clicks (S4). The
isolated viewer window this module used to open was removed by user decision
(L34): it added nothing the animator's own viewport does not already give them.

The application's exports carry their own frame rate (``GlobalSettings``:
``TimeMode`` plus ``CustomFrameRate``), and Blender's importer honours it — the
keys land on the written frames whatever the scene's rate, measured with a 30
fps probe imported into 24/30/60 fps scenes. The importer also rewrites the
importing scene's ``render.fps`` to that value, which is where the capture's
rate is read from before the animator's scene is put back.
"""

from __future__ import annotations

from pathlib import Path

import bpy

from . import captures, props

__all__ = [
    "capture_scene",
    "hide_capture",
    "hold_target_rig",
    "load_capture",
    "make_stepped",
    "release_target_rig",
    "schedule_load",
    "show_capture",
    "show_result",
    "source_armature",
    "tag_redraw",
]

#: Coalesces rapid listbox clicks into one deferred load.
_pending: tuple[str, str] | None = None

#: The name of the animator's scene the capture is linked into for a session.
#: Stored by name, never by reference: the animator can close that scene while
#: the session runs, and a dead datablock would raise on every repaint.
_LINKED: str | None = None

#: What ``hold_target_rig`` borrowed, by name for the same reason. ``None``
#: means the session is not holding a rig.
_HELD: dict | None = None


# --------------------------------------------------------------------------- #
# The scene
# --------------------------------------------------------------------------- #


def capture_scene() -> bpy.types.Scene:
    """The dedicated scene holding only the imported capture (S1)."""
    scene = bpy.data.scenes.get(props.CAPTURE_SCENE)
    if scene is None:
        scene = bpy.data.scenes.new(props.CAPTURE_SCENE)
        scene.render.fps = 24
        scene.unit_settings.system = "METRIC"
    return scene


def source_armature() -> bpy.types.Object | None:
    """The capture armature, found by marker so a rename never loses it."""
    scene = bpy.data.scenes.get(props.CAPTURE_SCENE)
    if scene is None:
        return None
    for obj in scene.objects:
        if obj.type == "ARMATURE" and obj.get(props.SOURCE_MARKER):
            return obj
    return None


def tag_redraw() -> None:
    """Repaint the 3D views: the capture is drawn in the animator's own viewport.

    Anything that changes what those views *should* show without a gesture of
    their own — the hover overlay, a colour change, the session starting or
    ending — calls this, because Blender will not redraw on its own schedule.
    """
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# --------------------------------------------------------------------------- #
# The session's two skeletons
# --------------------------------------------------------------------------- #


def show_capture(owner) -> tuple[bool, str]:
    """Link the capture into the animator's scene for the session (S4).

    It is linked **in addition** to its own scene, never moved out of it: the
    bake still samples it there, and ``hide_capture`` only removes this link.
    Bind pose is not a preference here — the animator maps the skeleton the
    capture was authored in, not a pose the animation invented at the current
    frame — and the two skeletons then sit at the same world origin they would
    have shared in the old viewer, so nothing about the mapping surface moves.
    """
    global _LINKED
    armature = source_armature()
    if armature is None:
        return False, "Load a capture before mapping bones"
    if armature.name not in owner.objects:
        owner.collection.objects.link(armature)
    _LINKED = owner.name
    armature.data.pose_position = "REST"
    tag_redraw()
    return True, f"{armature.name} is shown in bind pose"


def hide_capture(owner=None) -> None:
    """Unlink the capture from the animator's scene; the session is over (S4).

    Safe to call when nothing is linked, and safe on a file that was saved
    mid-session: with no recorded scene the given ``owner`` is tried instead, so
    a stale link never outlives the next session. The armature goes back to
    POSE — the state the bake samples and the state the animator expects — even
    though no viewport is drawing it any more.
    """
    global _LINKED
    name, _LINKED = _LINKED, None
    armature = source_armature()
    if armature is None:
        return
    scene = bpy.data.scenes.get(name) if name else owner
    if scene is not None and armature.name in scene.objects:
        scene.collection.objects.unlink(armature)
    armature.data.pose_position = "POSE"
    tag_redraw()


def show_result(owner) -> None:
    """Link the baked capture into the animator's scene, playing its animation (S8).

    The return bake writes onto the production skeleton, which lives in the
    capture's scene — a scene no window shows. Without this the animator would
    press Return, read "baked" in the panel, and see nothing. It is deliberately
    **not** ``show_capture``: that one puts the armature in bind pose for a
    mapping session, and here the whole point is the pose the bake just keyed.
    The link is recorded in ``_LINKED`` so ``hide_capture`` — which every session
    and every capture load goes through — still owns the unlinking, and an object
    the add-on borrowed is never left behind.
    """
    global _LINKED
    armature = source_armature()
    if armature is None:
        return
    if armature.name not in owner.objects:
        owner.collection.objects.link(armature)
    _LINKED = owner.name
    armature.data.pose_position = "POSE"
    tag_redraw()


def hold_target_rig(rig) -> None:
    """Put the rig in bind pose for the session, remembering what to restore (S4).

    The rig already lives in the animator's scene — the capture joins it, not
    the other way round — so nothing is linked or moved here; only the one
    viewport state the session borrows is recorded. Bind pose for both is what
    makes a control and a capture bone comparable like against like, and it
    stops the rig's own animation from moving a control away from where it sits.
    """
    global _HELD
    if _HELD is not None and _HELD["name"] != rig.name:
        release_target_rig()
    if _HELD is None:
        _HELD = {"name": rig.name, "pose_position": rig.data.pose_position}
    rig.data.pose_position = "REST"
    tag_redraw()


def release_target_rig() -> None:
    """Put the rig back the way the session found it.

    Safe to call when nothing is held: a session that ended twice, or one whose
    rig the animator deleted, must not raise.
    """
    global _HELD
    record, _HELD = _HELD, None
    if record is None:
        return
    rig = bpy.data.objects.get(record["name"])
    if rig is not None:
        rig.data.pose_position = record["pose_position"]
        tag_redraw()


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #


def schedule_load(owner_name: str, name: str) -> None:
    """Load ``name`` on the next tick — never inside an RNA update callback."""
    global _pending
    _pending = (owner_name, name)
    if not bpy.app.timers.is_registered(_deferred_load):
        bpy.app.timers.register(_deferred_load, first_interval=0.0)


def _deferred_load():
    global _pending
    request, _pending = _pending, None
    if request is not None:
        owner = bpy.data.scenes.get(request[0])
        from . import prefs

        preferences = prefs.preferences(bpy.context)
        directory = "" if preferences is None else preferences.capture_folder
        if owner is not None:
            ok, message = load_capture(owner, request[1], directory)
            props.report(owner, message)
            if not ok:
                owner.capture_loaded = ""
    return None


def load_capture(owner, name: str, directory: str) -> tuple[bool, str]:
    """Import ``name`` as the single source armature, swapping when possible.

    Returning ``(ok, message)`` keeps every failure visible in the panel (S9);
    the caller never has to guess why nothing loaded.
    """
    if owner.capture_loaded == name and source_armature() is not None:
        return True, f"{name} is already loaded"

    path = captures.resolve_capture(
        directory, name, props.explicit_path(owner, name)
    )
    if path is None or not path.is_file():
        return False, f"Capture not found: {name}"

    try:
        created, fps, frame_scale = _import(path)
    except RuntimeError as error:
        return False, f"{name} could not be imported: {error}"

    armatures = [obj for obj in created if obj.type == "ARMATURE"]
    if not armatures:
        _remove(created)
        return False, f"{name} holds no armature"

    incoming = armatures[0]
    action = _action_of(incoming)
    if action is None:
        _remove(created)
        return False, f"{name} holds no animation"

    existing = source_armature()
    if existing is not None and _same_bones(existing, incoming):
        # S3: the capture changed, the skeleton did not — swap the action and
        # drop the duplicate so the viewport camera never jumps.
        _adopt(existing, action)
        _remove([obj for obj in created if obj is not incoming])
        _remove([incoming])
        source = existing
    else:
        if existing is not None:
            _remove([existing])
        _remove([obj for obj in created if obj is not incoming])
        source = incoming
        source.name = props.SOURCE_NAME

    _mark(source)
    make_stepped(action)
    rescale_keys(action, frame_scale)
    _publish(owner, action, fps)
    owner.capture_loaded = name
    return True, f"Loaded {name} ({len(source.data.bones)} bones)"


def rescale_keys(action, scale: float) -> int:
    """Put the imported keys back on the frames that authored them.

    Blender converts FBX times with the *integer* ``render.fps``: a 27.5 fps
    capture stores ``render.fps = 28`` and ``fps_base = 28 / 27.5``, so authored
    frame 2 lands on 2.036364. The action is stepped (``make_stepped``), so
    sampling frame 2 would read the *previous* key's pose — a whole key of error,
    not a rounding one. Dividing the positions by the scale the importer reported
    puts every key back where the animator authored it, which is the frame the
    tool bakes, exports, and shows.

    Returns how many keys were moved.
    """
    if scale <= 0.0 or abs(scale - 1.0) <= 1e-9:
        return 0
    moved = 0
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    for point in fcurve.keyframe_points:
                        point.co[0] /= scale
                        point.handle_left[0] /= scale
                        point.handle_right[0] /= scale
                        authored = point.co[0]
                        if abs(authored - round(authored)) <= 1e-3:
                            point.co[0] = round(authored)
                        moved += 1
                    fcurve.update()
    return moved


def make_stepped(action) -> int:
    """Force CONSTANT on every key of ``action``, and return how many.

    Blender's FBX importer never reads ``KeyAttrFlags``: its own source says
    *"Currently, linear interpolation is assumed, but FBX does store how keyframes
    should be interpolated"* (``import_fbx.py:716``), so a capture that leaves
    this application stepped (``KeyAttrFlags`` ``24836`` = CONSTANT) comes back
    looking smooth. The viewport would then show in-between poses that do not
    exist in the animator's file, which is the one thing this tool must not do.

    The return bake calls this too, for the same reason in the other direction:
    what leaves the add-on is a set of golden poses, never a curve (S8).
    """
    points = []
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                points.extend(kp for fcurve in bag.fcurves for kp in fcurve.keyframe_points)
    for point in points:
        point.interpolation = "CONSTANT"
    return len(points)


def _import(path: Path) -> tuple[list[bpy.types.Object], float, float]:
    """Import one capture through the legacy FBX importer, then move it.

    ``bpy.ops.import_scene.fbx`` IS the legacy importer in Blender 5.2: the new
    one is registered as a name only and its operator RNA is not available, so
    the legacy path is the one that actually runs and the one that carries
    ``automatic_bone_orientation``. That flag is on deliberately: left at its
    default the importer keeps the FBX-authored bone axes, which flips which end
    of a bone is its head and leaves every bone's local Y pointing the same way
    regardless of where the bone goes (measured on a 30 fps capture: with the
    default ``Pelvis`` spans y 90 -> 170, with it on, y 90 -> 10, and the bones
    that point down get ``y = (0,-1,0)`` instead of ``(0,1,0)``). The animator's
    skeleton was being drawn inside-out.

    The importer must *not* run under ``temp_override``: it builds the armature
    by entering edit mode through an operator, and that operator resolves the
    active object against the real context — an overridden scene yields an
    armature with zero bones and a ``KeyError`` on the first bone (measured, see
    ``blender_addon/tests/headless_smoke.py``). So the import runs plainly and
    the created objects are moved afterwards.

    The importer rewrites the importing scene's frame rate from the file's
    ``GlobalSettings``/``CustomFrameRate`` — that value *is* the capture's frame
    rate, so it is read before the snapshot is restored, and the animator's
    scene is left exactly as it was. ``fps_base`` is returned with it: that is
    the factor the importer multiplied every authored frame by, and the keys have
    to be divided by it to land on their authored frames again.

    A failure removes everything the attempt created, so a half-built state is
    never left behind (S9) — the animator's scene is the scene the import would
    otherwise pollute.
    """
    scene = capture_scene()
    working = bpy.context.scene
    snapshot = _snapshot(working)
    before = {obj.as_pointer() for obj in bpy.data.objects}
    actions_before = {action.as_pointer() for action in bpy.data.actions}
    try:
        result = bpy.ops.import_scene.fbx(
            filepath=str(path),
            use_anim=True,
            anim_offset=0.0,
            automatic_bone_orientation=True,
        )
        fps = working.render.fps / (working.render.fps_base or 1.0)
        frame_scale = working.render.fps_base or 1.0
    except RuntimeError:
        _discard(before, actions_before)
        raise
    finally:
        _restore(working, snapshot)
    if "FINISHED" not in result:
        _discard(before, actions_before)
        raise RuntimeError("the FBX importer refused the file")
    created = _created_since(before)
    _move_to(created, scene)
    return created, fps, frame_scale


def _created_since(before: set[int]) -> list[bpy.types.Object]:
    """Objects the import added, matched by pointer so a rename cannot confuse it."""
    return [obj for obj in bpy.data.objects if obj.as_pointer() not in before]


def _discard(before: set[int], actions_before: set[int]) -> None:
    """Remove everything a failed import created (S9)."""
    for obj in _created_since(before):
        bpy.data.objects.remove(obj, do_unlink=True)
    for action in list(bpy.data.actions):
        if action.as_pointer() not in actions_before and action.users == 0:
            bpy.data.actions.remove(action)


def _snapshot(scene) -> tuple:
    """The animator's scene state the importer is allowed to disturb."""
    return (
        scene.render.fps,
        scene.render.fps_base,
        scene.frame_start,
        scene.frame_end,
        scene.frame_current,
    )


def _restore(scene, snapshot: tuple) -> None:
    """Put the working scene back exactly as the importer found it."""
    fps, fps_base, start, end, current = snapshot
    scene.render.fps = fps
    scene.render.fps_base = fps_base
    scene.frame_start = start
    scene.frame_end = end
    # Assigned, never ``frame_set``: no handler — including this add-on's — runs.
    scene.frame_current = current


def _move_to(objects: list[bpy.types.Object], scene: bpy.types.Scene) -> None:
    for obj in objects:
        if obj.name in scene.objects:
            continue
        for collection in list(obj.users_collection):
            collection.objects.unlink(obj)
        scene.collection.objects.link(obj)


def _remove(objects) -> None:
    for obj in objects:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)


def _mark(armature: bpy.types.Object) -> None:
    armature[props.SOURCE_MARKER] = True
    armature.show_in_front = True


def _action_of(armature: bpy.types.Object):
    data = armature.animation_data
    return None if data is None else data.action


def _adopt(source: bpy.types.Object, action) -> None:
    """Give ``source`` the incoming action, binding its slot explicitly.

    Blender 4.4+ actions are slotted: assigning the action alone can leave the
    animation unbound, so the slot is selected by hand.
    """
    source.animation_data_create()
    source.animation_data.action = action
    slots = getattr(action, "slots", None)
    if slots and hasattr(source.animation_data, "action_slot"):
        source.animation_data.action_slot = slots[0]


def _same_bones(left: bpy.types.Object, right: bpy.types.Object) -> bool:
    return {bone.name for bone in left.data.bones} == {
        bone.name for bone in right.data.bones
    }


def _publish(owner, action, fps: float) -> None:
    """Publish the capture's frames and rate to the animator's scene (S1)."""
    scene = capture_scene()
    start, end = action.frame_range
    first, last = int(round(start)), int(round(end))
    owner.capture_first = first
    owner.capture_last = last
    owner.capture_fps = round(float(fps if fps > 0.0 else 24.0), 6)
    # ``render.fps`` is an integer, so the exact rate lives in ``fps_base``: the
    # keys are on their authored frames now, and 28/27.5 makes the capture's own
    # scene play at the 27.5 fps it was authored at. The rate itself is rounded
    # to six decimals because ``fps_base`` is stored as float32 (27.5 reads back
    # as 27.5000004, and a re-export would write that noise as CustomFrameRate).
    scene.render.fps = max(int(round(owner.capture_fps)), 1)
    scene.render.fps_base = scene.render.fps / owner.capture_fps
    scene.frame_start = first
    scene.frame_end = max(last, first)
    scene.frame_set(first)
    # The capture was replaced or re-adopted: the mapping links are keyed by
    # bone name and must repaint on whichever armature is showing now (S7).
    from . import mapping

    mapping.refresh_colours(owner)
