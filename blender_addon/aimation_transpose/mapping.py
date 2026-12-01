"""Click-to-map surface: link capture bones to rig controls (S4, S7).

The animator sees the capture in bind pose beside the rig, in **their own 3D
viewport**: a session links the capture armature into the animator's scene (and
hands it back on finish), so nothing of the tool's is left in their file and no
second window is needed. A normal click selects the capture bone; Ctrl-clicking a
visible, non-deform rig control stores the link and turns the capture bone green.
The mapping table also lets the animator choose either name from a searchable
selector, change the transfer mode, and add or remove rows. While the pointer
moves, the bone under it is named in the viewport, so nothing is mapped blind.

The gesture has to live in that viewport: a modal operator only receives mouse
events from the window it started in (measured on 5.2.3), and both armatures are
drawn there.

Everything here is ``bpy`` shell. The ray mathematics is pure and lives in
:mod:`picking`, which the repository's pytest run covers.
"""

# NOTE: no ``from __future__ import annotations`` here, and that is load-bearing.
# Blender reads operator properties from class annotations. Under the future
# import every annotation stays a *string*, and the callback Blender builds from
# that string runs in a namespace that does NOT carry this module's bindings:
# ``items=lambda self, context: _items(self, context)`` raised
# ``NameError: name '_items' is not defined`` every time the popup drew, which
# Blender swallowed, so the search popup opened with no rows and the console was
# the only place the error appeared (measured on 5.2.3). Definition order is not
# the cause — a helper above the class fails the same way — and names resolved
# while the annotation is *evaluated* (``name=``, ``description=``) are fine
# either way. Without the future import the annotation is evaluated in the class
# body, where ``_items`` resolves at call time like any module function.

import math

import blf
import bpy
from bpy_extras import view3d_utils
from mathutils import Vector

from . import picking, preview, props, retarget

__all__ = [
    "GREEN",
    "GREY",
    "PENDING",
    "AIMATION_OT_finish_mapping",
    "AIMATION_OT_map_bones",
    "AIMATION_OT_pick_target",
    "AIMATION_OT_edit_mapping",
    "AIMATION_OT_remove_mapping",
    "activate",
    "apply_edit",
    "available",
    "build_choices",
    "edit_choices",
    "finish",
    "link",
    "problem",
    "refresh_colours",
    "resolves",
    "remove_at",
    "unlink",
]

#: Colours the mapping surface paints on the capture bones. The animator learns
#: them once: grey means "still on the capture", green means "linked", amber
#: means "waiting for its control".
GREY = (0.35, 0.35, 0.35)
PENDING = (0.90, 0.55, 0.10)
GREEN = (0.15, 0.72, 0.25)

#: A click is accepted when the bone passes this close to the ray, as a share
#: of the skeleton's own size — absolute distances would mean one thing for a
#: hand and something else for a full body.
_PICK_SHARE = 0.10
_MIN_PICK_EXTENT = 1.0

#: The popup's identifier -> (label, (kind, object name, bone name)). Frozen
#: when the popup opens; ``execute`` never parses the identifier back into
#: parts, and the enum callback never rebuilds it from its own context.
_CHOICES: dict[str, tuple[str, tuple[str, str, str]]] = {}

_NO_CHOICE = "__none__"

#: A frozen target/source-choice snapshot for the mapping table's field popups.
_EDIT_CHOICES: dict[str, tuple[str, tuple[str, str, str]]] = {}
_EDIT_NONE = "__no_mapping_choice__"

#: The bone the pointer is over, the world point to hang its name on, and the
#: ``Region`` it was measured in (as a pointer, since a region datablock can be
#: torn down while the handler still holds the number). Empty whenever no bone
#: is under the pointer, which is what keeps the overlay invisible outside a
#: mapping session: a draw handler cannot ask Blender where the mouse is, so the
#: modal is the only thing that can carry that fact to the next redraw.
_HOVER: dict = {"label": "", "point": None, "region": None}

#: ``blf`` font slot and size. ``blf.size`` takes exactly two arguments in 5.2.3
#: (measured: the three-argument form raises ``TypeError``).
_HOVER_FONT = 0
_HOVER_FONT_SIZE = 15

_HOVER_HANDLE = None


# --------------------------------------------------------------------------- #
# The session
# --------------------------------------------------------------------------- #


def activate(owner) -> tuple[bool, str]:
    """Start (or resume) mapping: bind pose, grey bones, clicks armed (S4).

    Refuses with a named reason when there is nothing to map: without a capture
    there are no bones to click, and without a target rig a link would name a
    control that cannot be resolved later.
    """
    armature = preview.source_armature()
    if armature is None:
        return False, "Load a capture before mapping bones"
    rig = getattr(owner, "target_rig", None)
    if rig is None:
        return False, "Pick a target rig before mapping bones"
    if rig.type != "ARMATURE":
        return False, f"{rig.name} is not an armature"

    owner.mapping_active = True
    owner.mapping_pending = ""
    # Bind pose is not a preference here: the animator must click the skeleton
    # the capture was authored in, not a pose the animation invented at the
    # current frame.
    armature.data.show_bone_colors = True
    # The capture joins the animator's own scene for the session, and both
    # skeletons go to bind pose so a control and a capture bone are compared
    # like against like (S4).
    shown, message = preview.show_capture(owner)
    if not shown:
        owner.mapping_active = False
        return False, message
    preview.hold_target_rig(rig)
    refresh_colours(owner)
    return True, f"Mapping: click a capture bone ({len(owner.mapping_items)} linked)"


def finish(owner) -> None:
    """End the mapping session: the capture leaves the viewport (S4)."""
    owner.mapping_active = False
    owner.mapping_pending = ""
    _clear_hover()
    # The capture goes back to its own scene and the rig to its own pose: the
    # animator's viewport is theirs again, exactly as they left it.
    preview.hide_capture(owner)
    preview.release_target_rig()
    refresh_colours(owner)


def refresh_colours(owner) -> None:
    """Repaint every capture bone from the stored links (S4, S7).

    Grey: no link. Amber: the bone the animator just clicked, waiting for its
    control. Green: linked to a control that still exists. A link whose target
    vanished reads grey again instead of lying green — the panel counts those
    separately (S9).
    """
    armature = preview.source_armature()
    if armature is None:
        if owner.mapping_active:
            owner.mapping_active = False
            # No capture means no session; nothing of the tool's may outlive it.
            preview.hide_capture(owner)
            preview.release_target_rig()
        return
    if owner.mapping_active:
        # A reload during a session replaces the armature: the new one has to be
        # drawn where the clicks happen, or the session keeps mapping a skeleton
        # the animator cannot see (S9).
        preview.show_capture(owner)
    armature.data.show_bone_colors = True
    pending = owner.mapping_pending
    for bone in armature.data.bones:
        if bone.name == pending:
            _paint(armature, bone.name, PENDING)
            continue
        item = props.link_of(owner, bone.name)
        if item is not None and resolves(item):
            _paint(armature, bone.name, GREEN)
        else:
            _paint(armature, bone.name, GREY)


def unresolved(owner) -> int:
    """How many links point at a control that is no longer in the file (S9)."""
    return sum(1 for item in owner.mapping_items if not resolves(item))


def resolves(item) -> bool:
    """Whether the link's target control still exists under the stored name.

    Public because the bake has to answer the same question before it writes
    anything, and two answers to "does this link still point somewhere" would
    eventually disagree (S9).
    """
    if item.kind == "EMPTY":
        target = bpy.data.objects.get(item.object)
        return target is not None and target.type == "EMPTY"
    target = bpy.data.objects.get(item.object)
    if target is None or target.type != "ARMATURE":
        return False
    return item.target_bone in target.pose.bones


def _paint(armature, bone_name: str, colour: tuple[float, float, float]) -> None:
    """Set one bone's custom colour on the data and the pose side alike.

    ``BoneColor.custom`` is a read-only pointer to a ``ThemeBoneColorSet``
    (measured on 5.2.3): the colour is written through ``.normal``, and only
    after ``palette`` selects ``CUSTOM``.
    """
    bone = armature.data.bones.get(bone_name)
    if bone is not None:
        bone.color.palette = "CUSTOM"
        bone.color.custom.normal = colour
    pose_bone = armature.pose.bones.get(bone_name)
    if pose_bone is not None:
        pose_bone.color.palette = "CUSTOM"
        pose_bone.color.custom.normal = colour


# --------------------------------------------------------------------------- #
# Links
# --------------------------------------------------------------------------- #


def link(
    owner,
    bone: str,
    kind: str,
    object_name: str,
    target_bone: str = "",
    *,
    item=None,
) -> bool:
    """Store (or replace) ``bone``'s link to one rig control (S7).

    A new — or retargeted — link gets its S6 mode preset: an IK target takes the
    full transform, a capture root takes the captured displacement, everything
    else is FK rotation. Editing either name on an existing row passes ``item``
    so this same storage path preserves uniqueness, mode presets and colour
    refresh. Re-picking the same source/target leaves the mode alone.
    """
    if not bone:
        return False
    existing = props.link_of(owner, bone)
    if item is not None and existing is not None and existing != item:
        return False
    if item is None:
        item = existing
    fresh = item is None
    if fresh:
        item = owner.mapping_items.add()
    changed = (item.name, item.kind, item.object, item.target_bone) != (
        bone,
        kind,
        object_name,
        target_bone,
    )
    item.name = bone
    item.kind = kind
    item.object = object_name
    item.target_bone = target_bone
    if fresh or changed:
        item.mode = _preset_mode(owner, bone, kind, object_name, target_bone)
    owner.mapping_index = next(
        index for index, existing_item in enumerate(owner.mapping_items)
        if existing_item.name == bone
    )
    refresh_colours(owner)
    return True


def _preset_mode(owner, bone: str, kind: str, object_name: str, target_bone: str) -> str:
    """The S6 mode a link to this control should start in."""
    source = preview.source_armature()
    source_bone = None if source is None else source.pose.bones.get(bone)
    # Parentless in the capture = the root control ("Main" in a refined FBX),
    # which is the one link that carries the captured displacement.
    source_is_root = source_bone is not None and source_bone.parent is None
    rig = bpy.data.objects.get(object_name) if kind == "BONE" else None
    has_ik = rig is not None and _carries_ik(rig, target_bone)
    return retarget.mode_for(source_is_root, has_ik)


def _carries_ik(rig, bone_name: str) -> bool:
    """Whether ``bone_name`` is what an IK chain reaches for.

    Real rigs put the constraint on the *shin* and target a separate ``foot_ik``
    control (measured on the user's rig: ``MCH-shin_ik.L`` owns the constraint,
    ``MCH-forearm_ik.L`` is its target), so a bone counts as IK when it either
    carries an IK constraint itself or is the target/subtarget of one.
    """
    for pose_bone in rig.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.type != "IK":
                continue
            if pose_bone.name == bone_name:
                return True
            if constraint.target == rig and constraint.subtarget == bone_name:
                return True
    return False


def remove_at(owner, index: int) -> bool:
    """Remove the selected mapping row, so its source bone turns grey (S7)."""
    if index < 0 or index >= len(owner.mapping_items):
        return False
    owner.mapping_items.remove(index)
    owner.mapping_index = min(index, len(owner.mapping_items) - 1)
    refresh_colours(owner)
    return True


def unlink(owner, bone: str) -> bool:
    """Drop ``bone``'s link, so it turns grey again (S4)."""
    for index, item in enumerate(owner.mapping_items):
        if item.name == bone:
            return remove_at(owner, index)
    return False


def edit_choices(owner, field: str, index: int = -1) -> list:
    """Frozen-menu candidates for adding or editing one mapping row."""
    if field in {"ADD", "SOURCE"}:
        source = preview.source_armature()
        if source is None:
            return []
        excluded = {
            item.name
            for row_index, item in enumerate(owner.mapping_items)
            if item.name and (field == "ADD" or row_index != index)
        }
        if field == "SOURCE" and (
            index < 0 or index >= len(owner.mapping_items)
        ):
            return []
        return [
            (f"SOURCE:{bone.name}", bone.name, ("SOURCE", bone.name, ""))
            for bone in source.data.bones
            if bone.name not in excluded
        ]
    if field == "TARGET":
        if index < 0 or index >= len(owner.mapping_items):
            return []
        return [
            (identifier, label, target)
            for identifier, label, target in _targets(owner)
            if target[0] != "UNLINK"
        ]
    if field == "MODE":
        if index < 0 or index >= len(owner.mapping_items):
            return []
        return [
            (f"MODE:{identifier}", label, ("MODE", identifier, ""))
            for identifier, label, _description in retarget.MODES
        ]
    return []


def apply_edit(owner, field: str, index: int, target: tuple) -> bool:
    """Apply a frozen row-choice through ``link`` so its invariants stay shared."""
    if target not in {
        choice for _identifier, _label, choice in edit_choices(owner, field, index)
    }:
        return False
    if field == "ADD":
        _kind, source_bone, _target_bone = target
        rig = getattr(owner, "target_rig", None)
        object_name = (
            rig.name if rig is not None and rig.type == "ARMATURE" else ""
        )
        return link(owner, source_bone, "BONE", object_name, "")
    if index < 0 or index >= len(owner.mapping_items):
        return False
    item = owner.mapping_items[index]
    owner.mapping_index = index
    if field == "MODE":
        _kind, identifier, _unused = target
        item.mode = identifier
        return True
    if field == "SOURCE":
        _kind, source_bone, _target_bone = target
        return link(
            owner,
            source_bone,
            item.kind,
            item.object,
            item.target_bone,
            item=item,
        )
    if field == "TARGET":
        kind, object_name, target_bone = target
        return link(
            owner,
            item.name,
            kind,
            object_name,
            target_bone,
            item=item,
        )
    return False


# --------------------------------------------------------------------------- #
# The target-control popup
# --------------------------------------------------------------------------- #


def _controls(rig):
    """The rig's non-deform bones: the ones an animator actually manipulates.

    A control rig marks what the animator grabs with ``use_deform = False`` and
    what skins the mesh with ``True``, so listing every bone buries a dozen
    controls under a hundred deform bones. Only the *offer* is filtered: a link
    that already names a deform bone still resolves and still bakes.

    ``pose_bone.bone`` is the datablock carrying the flag — ``PoseBone`` itself
    has no ``use_deform``.
    """
    return [bone for bone in rig.pose.bones if not bone.bone.use_deform]


def _targets(owner):
    """Every control a link may point at: identifier, label and its triple.

    When the pending bone is already linked, the list opens with a
    ``Remove link`` entry, so unmapping needs no second gesture and no extra
    button: the same popup both sets and clears the link.

    The target rig's non-deform bones come first, then every empty in the file.
    One builder feeds both the popup and the lookup table, so confirming a
    choice never parses the identifier back into parts.
    """
    pending = getattr(owner, "mapping_pending", "")
    if pending and props.link_of(owner, pending) is not None:
        yield "UNLINK:-:", "Remove link", ("UNLINK", "", "")
    rig = getattr(owner, "target_rig", None)
    if rig is not None and rig.type == "ARMATURE":
        for bone in _controls(rig):
            yield (
                f"BONE:{rig.name}:{bone.name}",
                f"{rig.name}: {bone.name}",
                ("BONE", rig.name, bone.name),
            )
    for obj in bpy.data.objects:
        if obj.type != "EMPTY":
            continue
        yield f"EMPTY:{obj.name}:", f"{obj.name} (empty)", ("EMPTY", obj.name, "")


def build_choices(owner) -> list[tuple[str, str]]:
    """Every control a link may point at, as ``(identifier, label)`` pairs."""
    return [(identifier, label) for identifier, label, _target in _targets(owner)]


def available(owner) -> int:
    """How many controls the picker would offer right now (S9)."""
    return sum(1 for _identifier, _label, _target in _targets(owner))


def problem(owner) -> str:
    """Why the picker has nothing to offer, or ``""`` when it has something.

    The panel shows this instead of an empty list the animator has to guess
    about: a popup with no rows reads as a broken tool, and the reason is
    almost always one of these three.
    """
    if owner is None:
        return "No scene is available in this context"
    rig = getattr(owner, "target_rig", None)
    if rig is None:
        return "Pick a target rig first"
    if rig.type != "ARMATURE":
        return f"{rig.name} is not an armature"
    if not _controls(rig) and not any(obj.type == "EMPTY" for obj in bpy.data.objects):
        return f"{rig.name} has no non-deform controls and the file has no empties"
    return ""


def _refresh_choices(owner) -> int:
    """Freeze the popup's list and its identifier -> target table.

    Called when the popup opens. The enum callback then serves this snapshot
    instead of rebuilding it, because the context Blender hands an enum
    callback is not the one the operator was invoked with: resolving the
    owning scene there is how a search popup ends up drawing an empty list.
    """
    _CHOICES.clear()
    for identifier, label, target in _targets(owner):
        _CHOICES[identifier] = (label, target)
    return len(_CHOICES)


class AIMATION_OT_pick_target(bpy.types.Operator):
    """Searchable popup listing the rig controls (S4)."""

    bl_idname = "aimation.pick_target"
    bl_label = "Pick Control"
    bl_description = "Choose the rig control that drives the clicked capture bone"
    bl_property = "choice"
    bl_options = {"REGISTER", "INTERNAL"}

    choice: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Control",
        description="Bones of the target rig and the empties in the file",
        items=lambda self, context: _items(self, context),
    )

    def invoke(self, context, event):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        if not scene.mapping_pending:
            props.report(scene, "Click a capture bone first")
            self.report({"WARNING"}, "Click a capture bone first")
            return {"CANCELLED"}
        count = _refresh_choices(scene)
        if not count:
            reason = problem(scene) or "No controls available"
            props.report(scene, reason)
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        bone = scene.mapping_pending
        if not bone:
            props.report(scene, "Click a capture bone first")
            self.report({"WARNING"}, "Click a capture bone first")
            return {"CANCELLED"}
        entry = _CHOICES.get(self.choice)
        if entry is None:
            # The list is frozen whenever the popup opens, so an identifier
            # that is not in it means the file changed under the popup: refuse
            # by name rather than link a control that is no longer there (S9).
            props.report(scene, "That control is no longer available; try again")
            self.report({"WARNING"}, "That control is no longer available")
            return {"CANCELLED"}
        label, target = entry
        kind, object_name, target_bone = target
        if kind == "UNLINK":
            unlink(scene, bone)
            scene.mapping_pending = ""
            props.report(scene, f"{bone}: link removed")
            return {"FINISHED"}
        link(scene, bone, kind, object_name, target_bone)
        scene.mapping_pending = ""
        props.report(scene, f"{bone} -> {label}")
        return {"FINISHED"}

    def cancel(self, context):
        # A dismissed popup must not leave its bone amber forever: the animator
        # is still mapping, they simply changed their mind about this one.
        scene = props.tool_scene(context)
        if scene is not None and scene.mapping_active and scene.mapping_pending:
            scene.mapping_pending = ""
            refresh_colours(scene)


def _refusal(context) -> str | None:
    """Why the modal cannot own this click, or ``None`` when it can.

    A modal only receives mouse events from the window it started in, and it
    reads the ray out of a 3D view of that window, so it must start in a
    viewport showing the scene the capture was linked into.
    """
    scene = props.tool_scene(context)
    if scene is None:
        return "No scene is available here to map bones in"
    window = getattr(context, "window", None)
    if window is None:
        return "Start mapping from a 3D viewport, not from a menu"
    if getattr(window, "scene", None) != scene:
        return "Start mapping from a 3D viewport of this scene"
    return None


def _mapping_click(owner, window, mouse_x: float, mouse_y: float, ctrl: bool) -> str:
    """Handle the two-step gesture: click a source, then Ctrl-click its target."""
    if ctrl:
        source_bone = getattr(owner, "mapping_pending", "")
        if not source_bone:
            return "Click a capture bone before Ctrl-clicking its control"
        rig = getattr(owner, "target_rig", None)
        if rig is None or rig.type != "ARMATURE":
            return "Pick a target rig before Ctrl-clicking a control"
        candidates = _clickable_controls(rig)
        target_bone = _bone_under(
            window,
            mouse_x,
            mouse_y,
            armature=rig,
            bone_names=candidates,
        )
        if target_bone is None:
            return f"{source_bone}: {_miss_reason(rig, window, mouse_x, mouse_y, candidates)}"
        if not link(owner, source_bone, "BONE", rig.name, target_bone):
            return f"{source_bone}: this control is already linked to another capture bone"
        owner.mapping_pending = ""
        refresh_colours(owner)
        _clear_hover()
        return f"{source_bone} -> {rig.name}: {target_bone}"

    source_bone = _bone_under(window, mouse_x, mouse_y)
    if source_bone is None:
        # A miss here is *not* a failed link, and saying so with the link
        # instruction is what made an earlier report impossible to act on: the
        # animator could not tell a modifier that never arrived from a control
        # that was not under the pointer (L35).
        pending = owner.mapping_pending
        if pending:
            return f"No capture bone under the pointer (armed: {pending})"
        return "No visible capture bone under the cursor"
    owner.mapping_pending = source_bone
    _clear_hover()
    refresh_colours(owner)
    return f"{source_bone}: Ctrl-click a visible rig control"


class AIMATION_OT_map_bones(bpy.types.Operator):
    """Modal picking of the capture bones to map (S4)."""

    bl_idname = "aimation.map_bones"
    bl_label = "Map Bones"
    bl_description = (
        "Click a capture bone, then Ctrl-click its rig control; "
        "Esc or right-click finishes"
    )
    bl_options = {"REGISTER"}

    def invoke(self, context, event):
        refusal = _refusal(context)
        scene = props.tool_scene(context)
        if refusal is not None:
            if scene is not None:
                props.report(scene, refusal)
            self.report({"WARNING"}, refusal)
            return {"CANCELLED"}
        if scene is None:  # unreachable: _refusal refuses that case first
            return {"CANCELLED"}
        ok, message = activate(scene)
        props.report(scene, message)
        if not ok:
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        scene = props.tool_scene(context)
        if scene is None or not scene.mapping_active:
            context.window.cursor_modal_restore()
            return {"CANCELLED"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            finish(scene)
            context.window.cursor_modal_restore()
            props.report(scene, f"Mapping finished ({len(scene.mapping_items)} linked)")
            return {"FINISHED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            props.report(
                scene,
                _mapping_click(
                    scene,
                    context.window,
                    event.mouse_x,
                    event.mouse_y,
                    event.ctrl,
                ),
            )
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            # A draw handler cannot ask Blender where the pointer is, so the
            # modal carries the position to the next redraw. PASS_THROUGH keeps
            # orbit, pan and zoom working while the label follows the pointer.
            # The repaint is asked of every 3D view rather than of
            # ``context.area``, because a modal's context area is not something
            # this can rely on being set.
            if _track_hover(scene, context.window, event.mouse_x, event.mouse_y):
                preview.tag_redraw()
            return {"PASS_THROUGH"}
        # Everything else (orbit, pan, zoom, the timeline) keeps working: the
        # animator navigates while mapping.
        return {"PASS_THROUGH"}


class AIMATION_OT_finish_mapping(bpy.types.Operator):
    """End the mapping session from the panel (S4)."""

    bl_idname = "aimation.finish_mapping"
    bl_label = "Finish Mapping"
    bl_description = "Stop mapping and give the viewport back"
    bl_options = {"REGISTER"}

    def execute(self, context):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        finish(scene)
        props.report(scene, f"Mapping finished ({len(scene.mapping_items)} linked)")
        return {"FINISHED"}


# --------------------------------------------------------------------------- #
# Picking
# --------------------------------------------------------------------------- #


def _bone_under(
    window, mouse_x: float, mouse_y: float, armature=None, bone_names=None
) -> str | None:
    """The bone closest to the click ray, in armature space.

    ``armature`` defaults to the capture, because arming a bone must only ever
    name the skeleton being mapped; Ctrl-click passes the target rig and its
    allowed control-bone names. Hidden bones are never clickable.
    """
    armature = preview.source_armature() if armature is None else armature
    if armature is None:
        return None
    view_layer = getattr(window, "view_layer", None)
    if (
        view_layer is not None
        and hasattr(armature, "visible_get")
        and not armature.visible_get(view_layer=view_layer)
    ):
        return None
    ray = _ray(window, mouse_x, mouse_y)
    if ray is None:
        return None
    origin, direction = ray[0], ray[1]
    inverse = armature.matrix_world.inverted()
    local_origin = inverse @ origin
    local_direction = inverse.to_3x3() @ direction
    segments = [
        (bone.name, tuple(bone.head_local), tuple(bone.tail_local))
        for bone in _visible_bones(armature)
        if bone_names is None or bone.name in bone_names
    ]
    return _pick(segments, tuple(local_origin), tuple(local_direction))


def _clickable_controls(rig) -> set[str]:
    """The rig controls a Ctrl-click can land on: non-deform and visible (S4).

    The two filters are deliberately separate from the pick: a control that the
    animator cannot see is not a control they can click, and *why* the set came
    back empty is the difference between a hidden skeleton and a stray pointer.
    """
    controls = {bone.name for bone in _controls(rig)}
    visible = {bone.name for bone in _visible_bones(rig)}
    return controls & visible


def _miss_reason(rig, window, mouse_x, mouse_y, candidates) -> str:
    """Why no control was picked, in words the animator can act on (S9).

    Three unrelated causes end in the same ``None``: no control is visible at
    all, the pointer is outside the 3D view, or the pointer is simply not near a
    control — and a fourth case is the one that used to be invisible, a *deform*
    bone under the pointer, which is drawn but is never linkable. They need four
    different fixes, so they never share one message: a single sentence for all
    of them is what left an earlier report undiagnosable (L35).

    Everything is measured in the rig's own space, exactly as ``_bone_under``
    picks, so the distance this reports is the one the pick compared against its
    radius. Never raises: it runs on the failure path of a modal.
    """
    if not candidates:
        total = len(_controls(rig))
        return f"no control of {rig.name} is visible (all {total} are hidden)"
    ray = _ray(window, mouse_x, mouse_y)
    if ray is None:
        return "the pointer is not over a 3D view of this window"
    under = _bone_under(window, mouse_x, mouse_y, armature=rig)
    if under is not None and under not in candidates:
        return f"{under} is a deform bone: Ctrl-click needs a rig control"
    inverse = rig.matrix_world.inverted()
    origin = tuple(inverse @ ray[0])
    direction = tuple(inverse.to_3x3() @ ray[1])
    segments = [
        (bone.name, tuple(bone.head_local), tuple(bone.tail_local))
        for bone in _visible_bones(rig)
        if bone.name in candidates
    ]
    hit = picking.nearest_segment(origin, direction, segments)
    if hit is None or not math.isfinite(hit[1]):
        return "no control under the pointer"
    radius = _pick_threshold(segments)
    return (
        f"no control under the pointer"
        f" (nearest is {hit[0]} at {hit[1] * 100.0:.0f} cm, radius {radius * 100.0:.0f} cm)"
    )


def _pick(segments, origin, direction) -> str | None:
    """The closest segment name, or ``None`` when the ray misses everything."""
    hit = _pick_hit(segments, origin, direction)
    return None if hit is None else hit[0]


def _pick_threshold(segments) -> float:
    """The click radius for one skeleton: a share of its own extent (S4).

    Scaled per skeleton rather than fixed in metres, so the same gesture works
    on a 1.8 m capture and on a rig authored in centimetres.
    """
    points = [Vector(head) for _name, head, _tail in segments]
    points.extend(Vector(tail) for _name, _head, tail in segments)
    if not points:
        return 0.0
    center = sum(points, Vector()) / len(points)
    extent = max((point - center).length for point in points) * 2.0
    return max(extent, _MIN_PICK_EXTENT) * _PICK_SHARE


def _pick_hit(segments, origin, direction):
    """The closest segment name and ray distance, inside the skeleton's radius."""
    threshold = _pick_threshold(segments)
    if threshold <= 0.0:
        return None
    return picking.pick_bone(origin, direction, segments, max_distance=threshold)


def _ray(window, mouse_x: float, mouse_y: float):
    """The click ray in world space, from the viewport under the mouse.

    Returns ``(origin, direction, region)``: the region is what tells the hover
    overlay which 3D view the pointer is in, since the draw handler runs for
    every one of them.
    """
    if window is None or window.screen is None:
        return None
    for area in window.screen.areas:
        if area.type != "VIEW_3D":
            continue
        if not _inside(area, mouse_x, mouse_y):
            continue
        region_3d = area.spaces.active.region_3d
        if region_3d is None:
            return None
        for region in area.regions:
            if region.type != "WINDOW":
                continue
            coordinate = _region_local(region, mouse_x, mouse_y)
            origin = view3d_utils.region_2d_to_origin_3d(region, region_3d, coordinate)
            direction = view3d_utils.region_2d_to_vector_3d(region, region_3d, coordinate)
            return origin, direction, region
    return None


def _region_local(region, mouse_x: float, mouse_y: float) -> tuple[float, float]:
    """A pointer position in window space, in the region's own coordinates.

    ``event.mouse_x`` and ``mouse_y`` are window-relative, and so are
    ``region.x``/``region.y`` — measured on 5.2.3, a 3D view whose area sits at
    ``(2, 87)`` reports its ``WINDOW`` region at ``(2, 87)`` as well — while
    every ``bpy_extras.view3d_utils`` projection wants coordinates relative to
    that region. Handing it window coordinates tilts the ray by the offset:
    87 pixels of error in the default layout, which only stayed unnoticed
    because the pick threshold is a generous world-space distance.
    """
    return (mouse_x - region.x, mouse_y - region.y)


def _inside(area, x: float, y: float) -> bool:
    return area.x <= x <= area.x + area.width and area.y <= y <= area.y + area.height


# --------------------------------------------------------------------------- #
# The hover overlay
# --------------------------------------------------------------------------- #


def _hover_text(armature, bone_name: str) -> str:
    """How a hovered bone is labelled: bare for the capture, qualified for a rig.

    A capture bone's own name answers "which bone am I mapping", so it is drawn
    alone. A rig control is qualified with its object because control rigs reuse
    bone names across sides and a file may hold more than one rig.
    """
    if armature is preview.source_armature():
        return bone_name
    return f"{armature.name}: {bone_name}"


def _visible_bones(armature):
    """Bones Blender can display for this armature in its current mode.

    ``Bone.hide`` applies to Edit Mode; ``PoseBone.hide`` hides bones outside
    Edit Mode. Bone collections add another viewport-visibility gate, including
    hidden ancestors and solo state. Bones with no collection membership remain
    visible by default.
    """
    editing = getattr(armature, "mode", "OBJECT") == "EDIT"
    pose_bones = armature.pose.bones
    for bone in armature.data.bones:
        if editing:
            if bone.hide:
                continue
        else:
            pose_bone = pose_bones.get(bone.name)
            if pose_bone is not None and pose_bone.hide:
                continue
        collections = bone.collections
        if collections and not any(
            collection.is_visible_effectively for collection in collections
        ):
            continue
        yield bone


def _hover_at(owner, window, mouse_x: float, mouse_y: float):
    """``(label, world point, region)`` for the bone under the pointer, or ``None``.

    Both armatures share one world-space ray. Pick the closest candidate rather
    than returning the first one within its own radius: the capture and rig can
    sit near each other, and the broader capture tolerance must not steal a
    pointer that is actually closer to a rig control.
    """
    ray = _ray(window, mouse_x, mouse_y)
    if ray is None:
        return None
    origin, direction, region = ray
    candidates = [preview.source_armature()]
    rig = getattr(owner, "target_rig", None)
    if rig is not None and getattr(rig, "type", "") == "ARMATURE":
        candidates.append(rig)
    closest = None
    for armature in candidates:
        if armature is None:
            continue
        view_layer = getattr(window, "view_layer", None)
        if (
            view_layer is not None
            and hasattr(armature, "visible_get")
            and not armature.visible_get(view_layer=view_layer)
        ):
            continue
        transform = armature.matrix_world
        segments = [
            (
                bone.name,
                tuple(transform @ bone.head_local),
                tuple(transform @ bone.tail_local),
            )
            for bone in _visible_bones(armature)
        ]
        hit = _pick_hit(segments, tuple(origin), tuple(direction))
        if hit is None or (closest is not None and hit[1] >= closest[0]):
            continue
        bone_name = hit[0]
        bone = armature.data.bones.get(bone_name)
        middle = (bone.head_local + bone.tail_local) / 2.0
        closest = (
            hit[1],
            _hover_text(armature, bone_name),
            transform @ middle,
        )
    if closest is None:
        return None
    return closest[1], closest[2], region


def _track_hover(owner, window, mouse_x: float, mouse_y: float) -> bool:
    """Refresh the hover label; report whether it changed.

    The caller redraws only on a change, so dragging the pointer along one bone
    does not repaint the viewport at mouse-move rate.
    """
    hover = _hover_at(owner, window, mouse_x, mouse_y)
    label = "" if hover is None else hover[0]
    point = None if hover is None else hover[1]
    region = None if hover is None else hover[2]
    changed = label != _HOVER["label"] or region is not _HOVER["region"]
    _HOVER["label"] = label
    _HOVER["point"] = point
    _HOVER["region"] = None if region is None else region.as_pointer()
    return changed


def _clear_hover() -> None:
    """Drop the label, so nothing keeps pointing at a bone nobody hovers.

    The repaint is asked for here as well: a label cleared without one stays on
    the screen until the viewport happens to redraw again.
    """
    _HOVER["label"] = ""
    _HOVER["point"] = None
    _HOVER["region"] = None
    preview.tag_redraw()


def _hover_region():
    """The ``(region, region_3d)`` to paint into, or ``None``.

    ``draw_handler_add`` installs on the space *type*, so this callback runs for
    every 3D view of every window on every redraw. Measured on 5.2.3: inside a
    handler ``bpy.context`` does describe the area and window being drawn, and
    both differ from draw to draw — so the label is painted only into the region
    the modal last measured the pointer in, which is the viewport the animator
    is actually working in.
    """
    pointer = _HOVER["region"]
    if pointer is None:
        return None
    context = bpy.context
    region = getattr(context, "region", None)
    if region is None or region.type != "WINDOW":
        return None
    if region.as_pointer() != pointer:
        return None
    region_3d = getattr(getattr(context, "space_data", None), "region_3d", None)
    if region_3d is None:
        return None
    return region, region_3d


def _draw_hover() -> None:
    """Paint the hovered bone's name beside it (S4).

    Declared with **no parameters**, and that is the contract rather than a
    style: Blender calls a draw handler with exactly the stored ``args`` tuple,
    and registration stores an empty one. A signature that asks for more raises
    ``TypeError`` on every redraw, Blender swallows it, and the overlay simply
    never appears — which is precisely how the first version of this failed on a
    real screen while every headless check stayed green.
    """
    label = _HOVER["label"]
    point = _HOVER["point"]
    if not label or point is None:
        return
    found = _hover_region()
    if found is None:
        return
    region, region_3d = found
    corner = view3d_utils.location_3d_to_region_2d(region, region_3d, point)
    if corner is None:  # the bone sits behind the viewport's camera
        return
    x, y = corner
    # Drawn twice instead of leaning on a shadow API: a plain white label
    # disappears over a bright skin.
    blf.size(_HOVER_FONT, _HOVER_FONT_SIZE)
    blf.color(_HOVER_FONT, 0.0, 0.0, 0.0, 1.0)
    blf.position(_HOVER_FONT, x + 11.0, y + 9.0, 0.0)
    blf.draw(_HOVER_FONT, label)
    blf.color(_HOVER_FONT, 1.0, 1.0, 1.0, 1.0)
    blf.position(_HOVER_FONT, x + 10.0, y + 10.0, 0.0)
    blf.draw(_HOVER_FONT, label)


def _items(self, context):
    """The list the search popup draws, served from the frozen snapshot.

    Rebuilding it here would re-resolve the owning scene from the context
    Blender hands an enum callback — which is not the one ``invoke`` ran
    with. The snapshot is taken in ``invoke`` and this function only reads it,
    so the popup cannot draw an empty list for a context reason.
    """
    if not _CHOICES:
        scene = props.tool_scene(context)
        if scene is not None:
            _refresh_choices(scene)
    if not _CHOICES:
        return [(_NO_CHOICE, "No controls available", "")]
    return [
        (identifier, label, "")
        for identifier, (label, _target) in _CHOICES.items()
    ]


def _edit_items(self, _context):
    """Serve the frozen list editor choices without re-resolving Blender context."""
    if not _EDIT_CHOICES:
        return [(_EDIT_NONE, "No choices available", "")]
    return [
        (identifier, label, "")
        for identifier, (label, _target) in _EDIT_CHOICES.items()
    ]


class AIMATION_OT_edit_mapping(bpy.types.Operator):
    """Edit a mapping name or mode from its table field, or add a row (S7)."""

    bl_idname = "aimation.edit_mapping"
    bl_label = "Choose Mapping Value"
    bl_description = "Choose a rig control, capture bone or mode for this mapping row"
    bl_property = "choice"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    index: bpy.props.IntProperty(default=-1)  # type: ignore[valid-type]
    field: bpy.props.EnumProperty(  # type: ignore[valid-type]
        items=(
            ("ADD", "Add", "Choose an unmapped capture bone"),
            ("TARGET", "Rig control", "Choose the target control"),
            ("SOURCE", "Capture bone", "Choose the source capture bone"),
            ("MODE", "Mode", "Choose what this link drives"),
        ),
        default="ADD",
    )
    source_key: bpy.props.StringProperty()  # type: ignore[valid-type]
    choice: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Mapping",
        description="Choose the mapping value",
        items=lambda self, context: _edit_items(self, context),
    )

    def invoke(self, context, _event):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        if scene.mapping_active:
            props.report(scene, "Finish mapping before editing table rows")
            self.report({"WARNING"}, "Finish mapping before editing table rows")
            return {"CANCELLED"}
        if self.field != "ADD":
            if self.index < 0 or self.index >= len(scene.mapping_items):
                self.report({"WARNING"}, "That mapping row is no longer available")
                return {"CANCELLED"}
            self.source_key = scene.mapping_items[self.index].name
        else:
            self.source_key = ""
        choices = edit_choices(scene, self.field, self.index)
        _EDIT_CHOICES.clear()
        _EDIT_CHOICES.update(
            (identifier, (label, target))
            for identifier, label, target in choices
        )
        if not _EDIT_CHOICES:
            message = (
                "Every capture bone already has a mapping"
                if self.field == "ADD"
                else "No choices are available for this mapping field"
            )
            props.report(scene, message)
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        if scene.mapping_active:
            props.report(scene, "Finish mapping before editing table rows")
            self.report({"WARNING"}, "Finish mapping before editing table rows")
            return {"CANCELLED"}
        entry = _EDIT_CHOICES.get(self.choice)
        if entry is None:
            message = "That mapping choice is no longer available; try again"
            props.report(scene, message)
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        label, target = entry
        if self.field != "ADD" and (
            self.index < 0
            or self.index >= len(scene.mapping_items)
            or scene.mapping_items[self.index].name != self.source_key
        ):
            message = "That mapping row changed; choose its value again"
            props.report(scene, message)
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        if not apply_edit(scene, self.field, self.index, target):
            message = (
                "That capture bone already has a mapping"
                if self.field == "SOURCE"
                else "That mapping choice is no longer available; try again"
            )
            props.report(scene, message)
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        if self.field == "ADD":
            props.report(scene, f"{target[1]} added; choose its rig control")
        elif self.field == "SOURCE":
            props.report(scene, f"Source bone set to {target[1]}")
        elif self.field == "MODE":
            item = scene.mapping_items[self.index]
            props.report(scene, f"{item.name} now drives {label}")
        else:
            item = scene.mapping_items[self.index]
            props.report(scene, f"{item.name} -> {label}")
        return {"FINISHED"}

    def cancel(self, context):
        _EDIT_CHOICES.clear()


class AIMATION_OT_remove_mapping(bpy.types.Operator):
    """Remove the selected mapping row (S7)."""

    bl_idname = "aimation.remove_mapping"
    bl_label = "Remove Mapping"
    bl_description = "Remove the selected rig-control mapping"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    index: bpy.props.IntProperty(default=-1)  # type: ignore[valid-type]

    def execute(self, context):
        scene = props.tool_scene(context)
        if scene is None:
            self.report({"WARNING"}, "No scene is available in this context")
            return {"CANCELLED"}
        if scene.mapping_active:
            props.report(scene, "Finish mapping before removing table rows")
            self.report({"WARNING"}, "Finish mapping before removing table rows")
            return {"CANCELLED"}
        if not remove_at(scene, self.index):
            props.report(scene, "Select a mapping row to remove")
            self.report({"WARNING"}, "Select a mapping row to remove")
            return {"CANCELLED"}
        props.report(scene, "Mapping row removed")
        return {"FINISHED"}


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #

_OPERATORS = (
    AIMATION_OT_map_bones,
    AIMATION_OT_pick_target,
    AIMATION_OT_edit_mapping,
    AIMATION_OT_remove_mapping,
    AIMATION_OT_finish_mapping,
)


def register() -> None:
    global _HOVER_HANDLE
    for operator in _OPERATORS:
        bpy.utils.register_class(operator)
    # Installed once for the space type, and inert until a mapping session puts
    # a label in ``_HOVER``: the handler leaves on its first line when the state
    # is empty, and otherwise paints in the one viewport the modal measured.
    if _HOVER_HANDLE is None:
        _HOVER_HANDLE = bpy.types.SpaceView3D.draw_handler_add(
            _draw_hover, (), "WINDOW", "POST_PIXEL"
        )


def unregister() -> None:
    global _HOVER_HANDLE
    if _HOVER_HANDLE is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_HOVER_HANDLE, "WINDOW")
        _HOVER_HANDLE = None
    _clear_hover()
    for operator in reversed(_OPERATORS):
        bpy.utils.unregister_class(operator)
