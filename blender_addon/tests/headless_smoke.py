"""Headless smoke for the transposition add-on's ``bpy`` shell (S1, S2, S3, S9).

Everything the add-on does — the capture's own scene, the import into *that*
scene, the frame-range binding, the action swap on reload, linking the capture
into the animator's scene for a mapping session, and the honest failure paths —
is real ``bpy`` behaviour and is checked here, the same policy the application's
FBX read bridge follows. What a viewport *draws* stays a manual check, as does
anything modal: ``--background`` has one window and cannot open a second one.

Run it from the repository root::

    & "C:/Program Files/Blender Foundation/Blender 5.2/blender.exe" \
        --background --factory-startup --python-exit-code 1 \
        --python blender_addon/tests/headless_smoke.py

It is self-contained: it writes three synthetic captures with the repository's
own FBX writer into a temporary folder, so nothing has to be committed.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import math
import re
import subprocess
import sys
import tempfile
import traceback
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for _entry in (str(REPO), str(REPO / "blender_addon")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import aimation_transpose as addon  # noqa: E402
import bpy  # noqa: E402
import mathutils  # noqa: E402
from aimation_transpose import (  # noqa: E402
    mapping,
    operators,
    preview,
    props,
    returnbake,
    transpose,
    ui,
)

from aimation_actor.adapters.io.fbx import binary, document  # noqa: E402
from aimation_actor.adapters.io.fbx_adapter import state_from_payload  # noqa: E402
from aimation_actor.core.models import (  # noqa: E402
    JointData,
    JointPose,
    Keyframe,
    Quaternion,
    Skeleton,
    TimelineState,
    Vector3,
)

_FAILURES: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    """Record one assertion instead of aborting, so one run reports everything."""
    if condition:
        print(f"  ok   {label}")
        return
    _FAILURES.append(label)
    print(f"  FAIL {label}" + (f" — {detail}" if detail else ""))


def near(colour, expected, tolerance: float = 0.02) -> bool:
    """Custom bone colours round-trip through 8-bit theme storage, not floats."""
    return all(
        abs(actual - wanted) <= tolerance
        for actual, wanted in zip(colour, expected, strict=True)
    )


# --------------------------------------------------------------------------- #
# Synthetic captures
# --------------------------------------------------------------------------- #


def _skeleton(extra_bone: str | None) -> Skeleton:
    joints = [
        JointData(name="Main", parent=None),
        JointData(name="Pelvis", parent="Main", rest_translation=Vector3(z=90.0)),
        JointData(name="L_Ankle", parent="Pelvis", rest_translation=Vector3(z=-80.0)),
    ]
    if extra_bone is not None:
        joints.append(
            JointData(name=extra_bone, parent="L_Ankle", rest_translation=Vector3(z=-10.0))
        )
    return Skeleton(joints=tuple(joints))


def _quat_x(angle_deg: float) -> Quaternion:
    """A rotation about the domain X axis (it moves both Y and Z)."""
    half = math.radians(angle_deg) / 2.0
    return Quaternion(math.cos(half), math.sin(half), 0.0, 0.0)


def write_capture(
    path: Path,
    frames: tuple[int, ...],
    extra_bone: str | None = None,
    angles: tuple[float, ...] | None = None,
    offsets: tuple[dict[str, Vector3], ...] | None = None,
    fps: float = 30.0,
) -> TimelineState:
    """Write one sparse capture with the application's writer.

    ``angles`` gives each key an X-axis spin. Without it every key is identity and
    the file cannot show a missing motion — which is exactly the blind spot that
    let the "keys but no movement" report through the first version of this smoke.

    ``offsets`` gives each key a translation per joint, on top of the bind offset.
    Without it every joint sits exactly on its rest position and the file cannot
    show a deleted translation channel — the same blind spot, one axis over.

    ``fps`` is the authored rate: a fractional one makes Blender place the keys
    on subframes, which is the only way to prove the bridge samples them exactly.

    Returns the authored state so a check can compare the bridge's domain output
    against what the writer was actually given, not against a re-import of it.
    """
    skeleton = _skeleton(extra_bone)
    keyframes = tuple(
        Keyframe(
            frame=frame,
            pose={
                name: JointPose(
                    rotation=(
                        _quat_x(angles[index]) if angles is not None else Quaternion.identity()
                    ),
                    translation=(
                        Vector3() if offsets is None else offsets[index].get(name, Vector3())
                    ),
                )
                for name in skeleton.names()
            },
        )
        for index, frame in enumerate(frames)
    )
    state = TimelineState(
        skeleton=skeleton,
        keyframes=keyframes,
        fps=fps,
        frame_start=frames[0],
        frame_end=frames[-1],
    )
    path.write_bytes(binary.serialize(document.build_document(state)))
    return state


# --------------------------------------------------------------------------- #
# Preferences stub
# --------------------------------------------------------------------------- #


class _StubPreferences:
    """Stands in for the add-on preferences block.

    The package is imported from this repository, not installed as a Blender
    extension, so it has no entry in ``context.preferences.addons``. Patching the
    lookup is enough to exercise the real code path — every caller goes through
    ``prefs.preferences`` at call time.
    """

    capture_folder = ""


def armature_objects() -> list[bpy.types.Object]:
    return [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]


def channel_values(action, data_path: str) -> dict:
    """The animated channels of one transform property, by component index.

    Read straight off the fcurves: ``FCurve.evaluate`` is deterministic and needs
    no depsgraph, so it pins what a viewport will really show. The *evaluated
    pose* of a non-active scene is not readable reliably in background mode
    (values lag or freeze depending on the window's own depsgraph), so "the
    skeleton visibly moves" stays a manual check, like the window itself.
    """
    curves = {}
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    if fcurve.data_path == data_path:
                        curves[fcurve.array_index] = fcurve
    return curves


def sample(channels: dict, frame: int) -> tuple:
    return tuple(round(channels[index].evaluate(frame), 4) for index in sorted(channels))


def key_positions(action) -> list[float]:
    """Every distinct frame position a key sits on, exactly — never rounded.

    ``key_frames`` rounds on purpose (the tool bakes on integer frames), so it
    cannot show a capture whose keys landed on subframes. This can.
    """
    positions: set[float] = set()
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    positions.update(
                        round(point.co[0], 6) for point in fcurve.keyframe_points
                    )
    return sorted(positions)


def paths_in(action) -> list[str]:
    """Every ``data_path`` an action animates, once each, in file order."""
    paths: list[str] = []
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    if fcurve.data_path not in paths:
                        paths.append(fcurve.data_path)
    return paths


def interpolations(action) -> set[str]:
    found = set()
    for layer in action.layers:
        for strip in layer.strips:
            for slot in action.slots:
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fcurve in bag.fcurves:
                    found.update(point.interpolation for point in fcurve.keyframe_points)
    return found


def key_frames(action, data_path: str) -> set[int]:
    """Every frame one transform property is keyed at, as integer frames."""
    frames = set()
    for fcurve in channel_values(action, data_path).values():
        frames.update(int(round(point.co[0])) for point in fcurve.keyframe_points)
    return frames


def same_quaternion(values, expected) -> bool:
    """Whether two quaternions are the same rotation.

    ``q`` and ``-q`` describe the same rotation and ``Matrix.to_quaternion`` is
    free to return either sign, so both are accepted. Values are compared after
    ``sample``'s rounding to four decimals, hence the tolerance.
    """
    if len(values) != len(expected):
        return False
    direct = max(abs(a - b) for a, b in zip(values, expected, strict=True))
    flipped = max(abs(a + b) for a, b in zip(values, expected, strict=True))
    return min(direct, flipped) <= 5e-4


def same_rotation(left: dict, right: dict, frame: int) -> bool:
    """Whether two quaternion channels carry the same rotation at ``frame``."""
    return same_quaternion(sample(left, frame), sample(right, frame))


def app_bridge_state(
    capture_path: Path, payload_path: Path
) -> tuple[TimelineState | None, str]:
    """Read a capture through the application's own Blender bridge.

    Returns ``(state, "")`` or ``(None, stderr_tail)``; the caller turns the
    failure into a named check instead of an exception.
    """
    process = subprocess.run(
        [
            bpy.app.binary_path,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(REPO / "aimation_actor" / "adapters" / "io" / "fbx" / "blender_import.py"),
            "--",
            str(capture_path),
            str(payload_path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if process.returncode != 0 or not payload_path.is_file():
        return None, process.stderr[-1200:]
    return state_from_payload(json.loads(payload_path.read_text(encoding="utf-8"))), ""


def domain_drift(authored: TimelineState, reimported: TimelineState) -> tuple[float, float]:
    """Worst translation (cm) and quaternion-component drift over the same keys."""
    by_frame = {keyframe.frame: keyframe for keyframe in reimported.keyframes}
    worst_translation = 0.0
    worst_rotation = 0.0
    for keyframe in authored.keyframes:
        other = by_frame.get(keyframe.frame)
        if other is None:
            return math.inf, math.inf
        for name, pose in keyframe.pose.items():
            actual = other.pose[name]
            worst_translation = max(
                worst_translation,
                math.dist(
                    (pose.translation.x, pose.translation.y, pose.translation.z),
                    (actual.translation.x, actual.translation.y, actual.translation.z),
                ),
            )
            direct = max(
                abs(left - right)
                for left, right in zip(
                    (pose.rotation.w, pose.rotation.x, pose.rotation.y, pose.rotation.z),
                    (
                        actual.rotation.w,
                        actual.rotation.x,
                        actual.rotation.y,
                        actual.rotation.z,
                    ),
                    strict=True,
                )
            )
            flipped = max(
                abs(left + right)
                for left, right in zip(
                    (pose.rotation.w, pose.rotation.x, pose.rotation.y, pose.rotation.z),
                    (
                        actual.rotation.w,
                        actual.rotation.x,
                        actual.rotation.y,
                        actual.rotation.z,
                    ),
                    strict=True,
                )
            )
            worst_rotation = max(worst_rotation, min(direct, flipped))
    return worst_translation, worst_rotation


def main() -> None:
    folder = Path(tempfile.mkdtemp(prefix="aimation-smoke-"))
    write_capture(folder / "b_take.fbx", frames=(0, 10, 20), angles=(0.0, 45.0, 90.0))
    # A capture whose root and pelvis really move. `b_take.fbx` keys every
    # translation at zero, so it cannot show a return bake that deletes one.
    write_capture(
        folder / "s8_take.fbx",
        frames=(0, 10, 20),
        extra_bone="L_Toe",
        angles=(0.0, 45.0, 90.0),
        offsets=(
            {"Main": Vector3(x=12.0, z=5.0), "Pelvis": Vector3(z=6.0)},
            {"Main": Vector3(x=18.0, z=9.0), "Pelvis": Vector3(z=2.5)},
            {"Main": Vector3(x=24.0, z=13.0), "Pelvis": Vector3(z=4.5)},
        ),
    )
    write_capture(folder / "a_take.fbx", frames=(0, 15, 30), angles=(0.0, 90.0, 180.0))
    write_capture(folder / "c_other.fbx", frames=(0, 10), extra_bone="R_Hand")
    (folder / "notes.txt").write_text("not a capture", encoding="utf-8")

    stub = _StubPreferences()
    stub.capture_folder = str(folder)
    addon.prefs.preferences = lambda context=None: stub  # type: ignore[assignment]

    addon.register()
    scene = bpy.context.scene

    # -- S4: nothing to map before a capture exists -------------------------- #
    ok, message = mapping.activate(scene)
    check(
        "mapping refuses without a capture, by name",
        not ok and "capture" in message.lower(),
        message,
    )

    # -- S2: the list ------------------------------------------------------ #
    count = props.refresh_captures(scene, bpy.context)
    names = [item.name for item in scene.capture_items]
    written = len(list(folder.glob("*.fbx")))
    check("the list holds only .fbx captures", count == written, f"count={count} names={names}")
    check("the list is sorted case-insensitively", names == sorted(names, key=str.casefold), names)

    # -- S2/S1: the first load --------------------------------------------- #
    # The animator's scene must come out of an import exactly as it went in.
    scene.render.fps = 24
    scene.render.fps_base = 1.0
    scene.frame_start = 1
    scene.frame_end = 250
    scene.frame_current = 7

    scene.capture_index = 0
    check("the listbox selection resolves to a name", props.selected_name(scene) == "a_take.fbx")

    # -- S3: same bones swap, different bones replace ----------------------- #
    preview._deferred_load()  # what the timer would run; timers never fire headless

    capture_scene = bpy.data.scenes.get(props.CAPTURE_SCENE)
    check("the capture's own scene exists", capture_scene is not None)
    in_capture_scene = [obj for obj in capture_scene.objects if obj.type == "ARMATURE"]
    check("exactly one armature lives in the capture's scene", len(in_capture_scene) == 1)
    check(
        "the animator's scene holds no capture between sessions",
        not [obj for obj in scene.objects if obj.type == "ARMATURE"],
    )
    if not in_capture_scene:
        return

    source = in_capture_scene[0]
    source_pointer = source.as_pointer()
    check("the source armature is marked", bool(source.get(props.SOURCE_MARKER)))
    # The legacy importer must run with automatic bone orientation: left at its
    # default it keeps the FBX-authored axes and the skeleton is drawn
    # inside-out. Measured on this very capture: the Pelvis bone's rest offset
    # goes DOWN from the hips, and only with the flag on does its tail end up
    # below its head.
    head = source.data.bones["Pelvis"].head_local
    tail = source.data.bones["Pelvis"].tail_local
    check(
        "a bone that extends downward actually points downward",
        tail.y < head.y,
        f"head={tuple(round(v, 2) for v in head)} tail={tuple(round(v, 2) for v in tail)}",
    )
    check(
        "the capture is imported through the legacy importer with bone orientation on",
        "automatic_bone_orientation=True" in inspect.getsource(preview._import),
    )
    # The tool owns no window (user decision, L34). Play/pause and the maximize
    # toggle went first (feature doc L14); the isolated viewer itself followed
    # because the animator's own viewport draws the capture just as well while a
    # session runs. What must never come back is the machinery behind it, so the
    # names and the API are both checked.
    check(
        "the viewer machinery is gone",
        not hasattr(preview, "open_window")
        and not hasattr(preview, "viewer_window")
        and "window_new" not in inspect.getsource(preview),
    )

    def registered(oper_id: str) -> bool:
        # `hasattr(bpy.ops.aimation, ...)` lies: attribute access always
        # succeeds and returns a lazy wrapper. Registration is only proven by
        # resolving the operator's RNA, which raises for anything unregistered.
        try:
            getattr(bpy.ops.aimation, oper_id).get_rna_type()
        except Exception:  # noqa: BLE001 - any failure means "not registered"
            return False
        return True

    check(
        "the play and maximize operators are gone",
        not registered("toggle_preview") and not registered("maximize_viewer"),
    )
    check(
        "the viewer operator is gone with the window",
        not registered("open_viewer"),
    )
    check(
        "mapping table edit and remove operators are registered",
        registered("edit_mapping") and registered("remove_mapping"),
    )
    check(
        "the playback timer is gone",
        not hasattr(addon, "playback") and "playback" not in sys.modules,
    )
    check("the source is shown in front", source.show_in_front is True)
    check(
        "the capture rests in pose, the state the bake samples",
        source.data.pose_position == "POSE",
        source.data.pose_position,
    )
    check(
        "the capture's frame range is published",
        (scene.capture_first, scene.capture_last) == (0, 30),
        f"{(scene.capture_first, scene.capture_last)}",
    )
    check(
        "the capture's frame rate reached its own scene",
        capture_scene.render.fps == 30,
        str(capture_scene.render.fps),
    )
    check("the loaded capture is recorded", scene.capture_loaded == "a_take.fbx")
    check(
        "the capture's scene starts on its first frame",
        capture_scene.frame_current == 0,
        str(capture_scene.frame_current),
    )
    check(
        "the tool keeps no session clock of its own",
        not hasattr(scene, "preview_frame") and not hasattr(scene, "preview_rest"),
    )
    check("no duplicate armature was left behind", len(armature_objects()) == 1)
    check(
        "the animator's scene is restored after the import",
        (
            scene.render.fps,
            scene.frame_start,
            scene.frame_end,
            scene.frame_current,
        )
        == (24, 1, 250, 7),
        (
            f"fps={scene.render.fps} range={(scene.frame_start, scene.frame_end)} "
            f"frame={scene.frame_current}"
        ),
    )

    # -- S1: the keys must actually move the skeleton ------------------------ #
    # Every capture this smoke first wrote used identity rotations, so it could
    # never have caught a frozen pose. Read the channels the
    # animator's file actually carries.
    action = source.animation_data.action
    channels = channel_values(action, 'pose.bones["L_Ankle"].rotation_quaternion')
    check(
        "the capture animated the skeleton's rotation",
        bool(channels),
        f"channels={sorted(channels)}",
    )
    at_first = sample(channels, scene.capture_first)
    at_key = sample(channels, scene.capture_first + 15)
    between = sample(channels, scene.capture_first + 20)
    at_last = sample(channels, scene.capture_last)
    check(
        "a keyed frame differs from the first frame",
        at_first != at_key,
        f"{at_first} vs {at_key}",
    )
    check(
        "a frame between keys holds the previous key (stepped, nothing invented)",
        between == at_key,
        f"{between} vs {at_key}",
    )
    check("the last key moves further still", at_last != between, f"{at_last} vs {between}")
    found = interpolations(action)
    check(
        "the tool re-asserts stepped keys over the importer's LINEAR",
        found == {"CONSTANT"},
        str(found),
    )

    # -- S1: the panel drives the animator's own scene ---------------------- #
    check(
        "the tool state resolves from the animator's window",
        props.tool_scene(types.SimpleNamespace(scene=scene)) == scene,
    )
    check(
        "the panel is reachable from a real scene",
        ui.AIMATION_PT_transpose.poll(types.SimpleNamespace(scene=scene)) is True,
    )
    check(
        "a context with no scene hides the panel instead of misbehaving",
        ui.AIMATION_PT_transpose.poll(types.SimpleNamespace(scene=None)) is False,
    )
    # Any scene is a working scene now: there is no separate display scene to walk back
    # from, and a leftover owner indirection would be dead weight.
    stranger = bpy.data.scenes.new("Stranger Scene")
    check(
        "every scene drives its own tool state",
        props.tool_scene(types.SimpleNamespace(scene=stranger)) == stranger,
    )
    check(
        "no session state is left on the scene type",
        all(
            bpy.types.Scene.bl_rna.properties.get(name) is None
            for name in ("preview_frame", "preview_rest", "preview_owner")
        ),
    )

    scene.capture_index = 1
    preview._deferred_load()
    in_capture_scene = [obj for obj in capture_scene.objects if obj.type == "ARMATURE"]
    check("a same-skeleton capture keeps one armature", len(armature_objects()) == 1)
    check(
        "a same-skeleton capture reuses the armature",
        bool(in_capture_scene) and in_capture_scene[0].as_pointer() == source_pointer,
    )
    check(
        "a same-skeleton capture rebinds the frame range",
        (scene.capture_first, scene.capture_last) == (0, 20),
        f"{(scene.capture_first, scene.capture_last)}",
    )
    check("a same-skeleton capture updates the record", scene.capture_loaded == "b_take.fbx")

    scene.capture_index = 2
    preview._deferred_load()
    in_capture_scene = [obj for obj in capture_scene.objects if obj.type == "ARMATURE"]
    check("a different skeleton still leaves one armature", len(armature_objects()) == 1)
    check(
        "a different skeleton replaces the source",
        bool(in_capture_scene) and in_capture_scene[0].as_pointer() != source_pointer,
    )
    if in_capture_scene:
        check("the replacement carries the new bone", "R_Hand" in in_capture_scene[0].data.bones)
        check(
            "the replacement keeps the normalised name",
            in_capture_scene[0].name == props.SOURCE_NAME,
            in_capture_scene[0].name,
        )

    # -- S9: honest failures ------------------------------------------------ #
    ok, message = preview.load_capture(scene, "nope.fbx", str(folder))
    check("a missing capture fails with a named reason", not ok and "nope.fbx" in message, message)

    broken = folder / "broken"
    broken.mkdir()
    (broken / "broken.fbx").write_bytes(b"")
    working_before = {obj.as_pointer() for obj in scene.objects}
    ok, message = preview.load_capture(scene, "broken.fbx", str(broken))
    check(
        "a failed import leaves no half-built state",
        not ok and len(armature_objects()) == 1,
        f"ok={ok} armatures={len(armature_objects())} reason={message}",
    )
    check(
        "the working scene is still free of imported objects",
        not [obj for obj in scene.objects if obj.as_pointer() not in working_before],
        [obj.name for obj in scene.objects],
    )

    stub.capture_folder = str(folder / "does-not-exist")
    count = props.refresh_captures(scene, bpy.context)
    check(
        "a missing folder is an empty list, not an error",
        count == 0 and scene.capture_index == -1,
        f"count={count} index={scene.capture_index}",
    )

    # -- S2: Import Capture is a single-file path ---------------------------- #
    # Importing one capture must not drag its whole folder in: the capture
    # folder field above the list is the whole-folder workflow (user decision,
    # feature doc L14). A hand-picked file joins the list remembering its own
    # path, and survives folder refreshes.
    check(
        "Import Capture does not adopt the picked file's folder",
        "preferences.capture_folder = folder" not in inspect.getsource(operators),
    )
    solo_folder = Path(tempfile.mkdtemp(prefix="aimation-smoke-single-"))
    write_capture(solo_folder / "solo_take.fbx", frames=(0, 10), angles=(0.0, 90.0))
    item = scene.capture_items.add()
    item.name = "solo_take.fbx"
    item.path = str(solo_folder / "solo_take.fbx")
    ok, message = preview.load_capture(scene, "solo_take.fbx", stub.capture_folder)
    check(
        "a hand-imported capture loads from its own path, folder aside",
        ok and scene.capture_loaded == "solo_take.fbx",
        message,
    )
    scene.capture_loaded = ""
    item.path = str(solo_folder / "gone.fbx")
    ok, message = preview.load_capture(scene, "solo_take.fbx", stub.capture_folder)
    check(
        "a hand-imported row whose file vanished fails with a named reason",
        not ok and "solo_take.fbx" in message,
        message,
    )
    item.path = str(solo_folder / "solo_take.fbx")
    count = props.refresh_captures(scene, bpy.context)
    rows = [(row.name, row.path) for row in scene.capture_items]
    check(
        "a hand-imported row survives a folder refresh",
        count == 0 and rows == [("solo_take.fbx", str(solo_folder / "solo_take.fbx"))],
        f"count={count} rows={rows}",
    )
    stub.capture_folder = str(solo_folder)
    count = props.refresh_captures(scene, bpy.context)
    rows = [(row.name, row.path) for row in scene.capture_items]
    check(
        "a folder row replaces a hand-imported row for the same file",
        count == 1 and rows == [("solo_take.fbx", "")],
        f"count={count} rows={rows}",
    )

    # -- S2: removing a capture from the list -------------------------------- #
    # The guard must hold while the selection MOVES, not only when the list
    # empties: a clamp that changes capture_index fires the RNA update, and an
    # unguarded update would schedule a load of the row the clamp lands on.
    stub.capture_folder = str(folder)
    count = props.refresh_captures(scene, bpy.context)
    scene.capture_index = 2
    preview._deferred_load()  # consume the scheduled load; the list is settled
    check("a row can be removed from the list", props.remove_capture(scene, "a_take.fbx"))
    check(
        "removing another row keeps the selection",
        props.selected_name(scene) == "c_other.fbx",
        props.selected_name(scene),
    )
    check("removing a row never schedules a load", preview._pending is None)
    check("removing a row leaves the loaded capture alone", scene.capture_loaded == "c_other.fbx")
    check("removing a missing row fails", not props.remove_capture(scene, "a_take.fbx"))
    stub.capture_folder = str(folder)
    count = props.refresh_captures(scene, bpy.context)
    check(
        "a refresh re-lists a removed folder file",
        count == written and "a_take.fbx" in [row.name for row in scene.capture_items],
        f"count={count}",
    )

    # -- S4/S7: the mapping surface ------------------------------------------ #
    # The smoke owns no rig, so one is built by hand: the mapping only needs an
    # armature to point at (and an empty to be offered by the popup).
    rig_data = bpy.data.armatures.new("Test Rig")
    rig = bpy.data.objects.new("Test Rig", rig_data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    # Control rigs mark the bones an animator manipulates with
    # ``use_deform = False`` and the ones that skin the mesh with ``True``. Both
    # kinds live in this fixture, because the picker offers the first kind only.
    edit_bone = rig_data.edit_bones.new("hand_ik")
    edit_bone.head = (0.0, 0.0, 0.0)
    edit_bone.tail = (0.0, 10.0, 0.0)
    edit_bone.use_deform = False
    deform_bone = rig_data.edit_bones.new("hand")
    deform_bone.head = (0.0, 10.0, 0.0)
    deform_bone.tail = (0.0, 20.0, 0.0)
    deform_bone.use_deform = True
    bpy.ops.object.mode_set(mode="OBJECT")

    # A rig whose bones are all deform has no control to offer, and that has to
    # be said by name instead of showing an empty popup (S9). Checked before the
    # fixture's empty exists: any empty in the file is a legal target, so with
    # one around the picker is not blocked and there is nothing to refuse.
    others = bpy.data.objects.new("Deform Only", bpy.data.armatures.new("Deform Only"))
    scene.collection.objects.link(others)
    bpy.context.view_layer.objects.active = others
    bpy.ops.object.mode_set(mode="EDIT")
    skinned = others.data.edit_bones.new("skinned")
    skinned.head = (0.0, 0.0, 0.0)
    skinned.tail = (0.0, 5.0, 0.0)
    skinned.use_deform = True
    bpy.ops.object.mode_set(mode="OBJECT")
    scene.target_rig = others
    check(
        "a rig with no non-deform bone is refused by name",
        "non-deform" in mapping.problem(scene),
        mapping.problem(scene),
    )
    check(
        "such a rig offers no bone to pick",
        not any(
            identifier.startswith("BONE:Deform Only:")
            for identifier, _ in mapping.build_choices(scene)
        ),
        str(list(mapping.build_choices(scene))),
    )
    scene.target_rig = None

    ctrl = bpy.data.objects.new("ctrl_hand", None)
    scene.collection.objects.link(ctrl)

    ok, message = mapping.activate(scene)  # still no rig
    check(
        "mapping refuses without a target rig, by name",
        not ok and "rig" in message.lower(),
        message,
    )
    scene.target_rig = rig
    ok, message = mapping.activate(scene)
    check("mapping starts with a capture and a rig", ok, message)
    armature = preview.source_armature()
    check(
        "mapping forces the bind pose",
        armature.data.pose_position == "REST",
        armature.data.pose_position,
    )
    check("mapping turns bone colours on", armature.data.show_bone_colors is True)
    # S4: the capture joins the animator's own viewport for the session — that is
    # the whole replacement for the removed viewer window — and stays in its own scene so
    # the bake can still sample it there.
    check(
        "the capture joins the animator's viewport while mapping",
        armature.name in scene.objects,
        str([obj.name for obj in scene.objects]),
    )
    check(
        "the capture keeps its own scene for the bake",
        bpy.data.scenes[props.CAPTURE_SCENE].objects.get(armature.name) is not None,
    )
    check(
        "the rig is shown in bind pose, not in its own animation",
        rig.data.pose_position == "REST",
        rig.data.pose_position,
    )
    check(
        "the rig is never moved out of the animator's scene",
        rig.name in scene.objects,
    )
    check(
        "the rig is not mistaken for the capture",
        preview.source_armature() is not None
        and preview.source_armature().name == props.SOURCE_NAME,
        str(preview.source_armature()),
    )
    check(
        "an unmapped bone is grey",
        near(armature.data.bones["L_Ankle"].color.custom.normal, mapping.GREY),
        str(tuple(armature.data.bones["L_Ankle"].color.custom.normal)),
    )

    choices = list(mapping.build_choices(scene))
    check(
        "the popup lists the rig's bones",
        any(identifier.startswith("BONE:Test Rig:hand_ik") for identifier, _ in choices),
        str(choices),
    )
    # A rig carries a hundred deform bones for a dozen controls; listing them
    # all buries the controls the animator actually maps to.
    check(
        "the popup offers control bones and never deform bones",
        any(identifier == "BONE:Test Rig:hand_ik" for identifier, _ in choices)
        and not any(identifier == "BONE:Test Rig:hand" for identifier, _ in choices),
        str(choices),
    )
    # L32: clicking a capture bone only arms it; Ctrl-clicking the visible rig
    # control completes the link directly and must not open the old picker popup.
    original_bone_under = mapping._bone_under
    original_mapping_bpy = mapping.bpy
    popup_calls = []
    target_candidates = set()
    capture_armature = armature

    def mapping_bone_under(
        _window, _mouse_x, _mouse_y, armature=None, bone_names=None
    ):
        if armature is None or armature == capture_armature:
            return "L_Ankle"
        if armature != rig:
            return None
        candidates = set(bone_names or ())
        target_candidates.update(candidates)
        return "hand_ik" if "hand_ik" in candidates and "hand" not in candidates else None

    mapping._bone_under = mapping_bone_under
    mapping.bpy = types.SimpleNamespace(
        data=bpy.data,
        ops=types.SimpleNamespace(
            aimation=types.SimpleNamespace(
                pick_target=lambda *args: popup_calls.append(args)
            )
        ),
    )
    modal_context = types.SimpleNamespace(
        scene=scene,
        window=types.SimpleNamespace(),
    )
    try:
        mapping.AIMATION_OT_map_bones.modal(
            None,
            modal_context,
            types.SimpleNamespace(
                type="LEFTMOUSE", value="PRESS", ctrl=False, mouse_x=20, mouse_y=20
            ),
        )
        pending_source = scene.mapping_pending
        pending_popup_calls = len(popup_calls)
        mapping.AIMATION_OT_map_bones.modal(
            None,
            modal_context,
            types.SimpleNamespace(
                type="LEFTMOUSE", value="PRESS", ctrl=True, mouse_x=20, mouse_y=20
            ),
        )
        direct_link = props.link_of(scene, "L_Ankle")
    finally:
        mapping._bone_under = original_bone_under
        mapping.bpy = original_mapping_bpy
        scene.mapping_pending = ""
    check(
        "a source click arms the capture bone without opening a popup",
        pending_source == "L_Ankle" and pending_popup_calls == 0,
        f"pending={pending_source!r} picker_calls={pending_popup_calls}",
    )
    check(
        "Ctrl-clicking a rig control completes the direct mapping",
        direct_link is not None
        and direct_link.target_bone == "hand_ik"
        and scene.mapping_pending == "",
        f"link={None if direct_link is None else (direct_link.object, direct_link.target_bone)}",
    )
    check(
        "a newly created mapping row becomes selected",
        scene.mapping_index >= 0
        and scene.mapping_items[scene.mapping_index].name == "L_Ankle",
        f"index={scene.mapping_index}",
    )
    check(
        "direct target selection excludes deform rig bones",
        "hand_ik" in target_candidates and "hand" not in target_candidates,
        str(target_candidates),
    )
    if direct_link is not None:
        mapping.unlink(scene, "L_Ankle")

    # L35: the pick runs for real here. The fixture above stubs ``_bone_under``,
    # so the geometric chain (ray -> inverse world transform -> threshold ->
    # nearest segment) was never exercised, and the panel answered *every*
    # failure with one sentence: a hidden control, a pointer outside the
    # viewport, a pointer nowhere near a control, and a deform bone under the
    # pointer all read "Ctrl-click a visible rig control". A report from that
    # screen cannot be acted on, which is exactly what happened.
    original_ray = mapping._ray
    original_matrix = rig.matrix_world.copy()
    rig.matrix_world = mathutils.Matrix.Translation((0.0, 0.0, 3.0))
    pick_window = types.SimpleNamespace(view_layer=bpy.context.view_layer)
    scene.target_rig = rig

    def aimed_along(local_point):
        """A ray crossing the rig from the side, through one point in its space.

        Deliberately not along the bones: ``hand_ik`` and ``hand`` share a line
        in this fixture, so an axial ray ties at distance zero and the winner is
        whatever order the armature yields. A perpendicular ray makes "nearest"
        mean something.
        """
        world = mathutils.Vector(local_point) + mathutils.Vector((0.0, 0.0, 3.0))
        anchor = world - mathutils.Vector((5.0, 0.0, 0.0))
        direction = mathutils.Vector((1.0, 0.0, 0.0))

        def ray(_window, _mouse_x, _mouse_y):
            return anchor, direction, None

        return ray

    try:
        # ``hand_ik`` spans local (0,0,0)..(0,10,0) and the rig sits 3 m up, so
        # (0, 5) in the rig's space is that bone's middle.
        mapping._ray = aimed_along((0.0, 5.0, 0.0))
        scene.mapping_pending = "L_Ankle"
        hit_message = mapping._mapping_click(scene, pick_window, 0, 0, True)
        picked = props.link_of(scene, "L_Ankle")
        # The row is removed below, which invalidates this struct: read what the
        # check needs while the link still exists.
        picked_target = None if picked is None else picked.target_bone
        hit_rows = [
            (item.name, item.kind, item.object, item.target_bone)
            for item in scene.mapping_items
        ]
        if picked is not None:
            mapping.unlink(scene, "L_Ankle")

        mapping._ray = aimed_along((0.0, 5.0, 2.0))
        scene.mapping_pending = "L_Ankle"
        far_message = mapping._mapping_click(scene, pick_window, 0, 0, True)

        mapping._ray = aimed_along((0.0, 15.0, 0.0))
        scene.mapping_pending = "L_Ankle"
        deform_message = mapping._mapping_click(scene, pick_window, 0, 0, True)
    finally:
        mapping._ray = original_ray
        rig.matrix_world = original_matrix
        scene.mapping_pending = ""
        scene.target_rig = rig
    check(
        "a Ctrl-click resolves the control through the real pick",
        picked_target == "hand_ik",
        f"rows={hit_rows} message={hit_message!r}",
    )
    check(
        "a Ctrl-click miss reports the nearest control and the radius",
        "hand_ik" in far_message and "cm" in far_message,
        far_message,
    )
    check(
        "a Ctrl-click on a deform bone is named as such, not as a miss",
        "deform" in deform_message,
        deform_message,
    )

    # S7: table fields expose target/source selectors, preserve one row per
    # source, and support adding and removing rows without bypassing link().
    if props.link_of(scene, "L_Ankle") is None:
        mapping.link(scene, "L_Ankle", "BONE", rig.name, "hand_ik")
    row_index = next(
        index for index, item in enumerate(scene.mapping_items) if item.name == "L_Ankle"
    )
    edit_choices = getattr(mapping, "edit_choices", None)
    apply_edit = getattr(mapping, "apply_edit", None)
    target_choices = (
        edit_choices(scene, "TARGET", row_index) if callable(edit_choices) else []
    )
    source_choices = (
        edit_choices(scene, "SOURCE", row_index) if callable(edit_choices) else []
    )
    add_choices = edit_choices(scene, "ADD", -1) if callable(edit_choices) else []
    target_values = {choice for _identifier, _label, choice in target_choices}
    source_values = {choice[1] for _identifier, _label, choice in source_choices}
    add_values = {choice[1] for _identifier, _label, choice in add_choices}
    check(
        "the target column selector lists rig controls and empties, not deform bones",
        ("BONE", rig.name, "hand_ik") in target_values
        and ("EMPTY", ctrl.name, "") in target_values
        and ("BONE", rig.name, "hand") not in target_values,
        str(target_values),
    )
    check(
        "the source column selector lists capture bones",
        "L_Ankle" in source_values and len(source_values) > 1,
        str(source_values),
    )
    mapping._EDIT_CHOICES.clear()
    mapping._EDIT_CHOICES.update(
        (identifier, (label, target))
        for identifier, label, target in target_choices
    )
    edit_items = mapping._edit_items(None, types.SimpleNamespace())
    mapping._EDIT_CHOICES.clear()
    check(
        "mapping field popup serves its frozen choices without context",
        [identifier for identifier, _label, _description in edit_items]
        == [identifier for identifier, _label, _target in target_choices],
        str(edit_items),
    )
    check(
        "Add only offers source bones not already mapped",
        "L_Ankle" not in add_values and add_values,
        str(add_values),
    )
    new_source = next(iter(add_values), "")
    add_choice = ("SOURCE", new_source, "")
    added = (
        callable(apply_edit)
        and bool(new_source)
        and apply_edit(scene, "ADD", -1, add_choice)
    )
    draft_index = scene.mapping_index if added else -1
    check(
        "Add creates a row for the selected capture bone",
        added
        and 0 <= draft_index < len(scene.mapping_items)
        and scene.mapping_items[draft_index].name == new_source,
        f"added={added} index={draft_index} source={new_source}",
    )
    incomplete = transpose.problem(scene)
    check(
        "a new mapping row with no target is counted as unresolved",
        callable(apply_edit)
        and added
        and mapping.unresolved(scene) == 1,
        f"unresolved={mapping.unresolved(scene)}",
    )
    check(
        "an incomplete row does not discard other valid bone links",
        added and incomplete == "",
        incomplete,
    )
    baked_links = transpose.links(scene, armature, rig)
    check(
        "the bake resolves complete rows and skips an incomplete draft",
        [item.source_bone for item in baked_links] == ["L_Ankle"],
        str([item.source_bone for item in baked_links]),
    )
    renamed_source = next(
        (name for name in source_values if name not in {"L_Ankle", new_source}), ""
    )
    renamed = (
        callable(apply_edit)
        and bool(renamed_source)
        and apply_edit(
            scene, "SOURCE", draft_index, ("SOURCE", renamed_source, "")
        )
    ) if added else False
    duplicate_source = (
        apply_edit(scene, "SOURCE", draft_index, ("SOURCE", "L_Ankle", ""))
        if added and callable(apply_edit)
        else True
    )
    target_empty = (
        apply_edit(scene, "TARGET", draft_index, ("EMPTY", ctrl.name, ""))
        if added and callable(apply_edit)
        else False
    )
    check(
        "source editing renames the row but refuses a duplicate source",
        renamed
        and scene.mapping_items[draft_index].name == renamed_source
        and not duplicate_source,
        f"renamed={renamed} duplicate={duplicate_source}",
    )
    check(
        "target editing updates the selected row",
        target_empty
        and scene.mapping_items[draft_index].kind == "EMPTY"
        and scene.mapping_items[draft_index].object == ctrl.name,
        f"updated={target_empty}",
    )
    mode_choices = (
        edit_choices(scene, "MODE", draft_index)
        if added and callable(edit_choices)
        else []
    )
    mode_values = {choice for _identifier, _label, choice in mode_choices}
    check(
        "the mode column selector offers every link mode",
        len(mode_values) == 3 and ("MODE", "FULL", "") in mode_values,
        str(mode_values),
    )
    mode_set = (
        apply_edit(scene, "MODE", draft_index, ("MODE", "FULL", ""))
        if added and callable(apply_edit)
        else False
    )
    check(
        "mode editing changes what the row drives",
        mode_set and scene.mapping_items[draft_index].mode == "FULL",
        f"set={mode_set} mode={scene.mapping_items[draft_index].mode}",
    )
    check(
        "mode editing refuses a value outside its own choice list",
        added
        and callable(apply_edit)
        and not apply_edit(scene, "MODE", draft_index, ("MODE", "SIDEWAYS", "")),
    )

    class LinkRowLayout:
        def __init__(self):
            self.widgets = []
            self.operator_context = "EXEC_REGION_WIN"

        def row(self, **_kwargs):
            return self

        def split(self, **_kwargs):
            return self

        def column(self, **_kwargs):
            return self

        def operator(self, identifier, text="", icon="NONE"):
            widget = types.SimpleNamespace(index=None, field="")
            self.widgets.append(
                ("operator", identifier, text, icon, widget, self.operator_context)
            )
            return widget

        def label(self, text="", **_kwargs):
            self.widgets.append(("label", text))

        def prop(self, _item, property_name, text=""):
            self.widgets.append(("prop", property_name, text))

    row_layout = LinkRowLayout()
    if added:
        ui.AIMATION_UL_links.draw_item(
            None, None, row_layout, scene, scene.mapping_items[draft_index],
            0, scene, "mapping_items", draft_index, 0
        )
    controls = [
        (widget[1], widget[2], widget[4].field, widget[5])
        for widget in row_layout.widgets
        if widget[0] == "operator"
    ]
    props_drawn = [
        widget[1] for widget in row_layout.widgets if widget[0] == "prop"
    ]
    check(
        "mapping rows draw target, source, then mode",
        len(controls) == 3
        and controls[0][1] == f"{ctrl.name} (empty)"
        and controls[0][2] == "TARGET"
        and controls[0][3] == "INVOKE_REGION_WIN"
        and controls[1][1] == renamed_source
        and controls[1][2] == "SOURCE"
        and controls[1][3] == "INVOKE_REGION_WIN"
        and controls[2][1] == "Full"
        and controls[2][2] == "MODE"
        and controls[2][3] == "INVOKE_REGION_WIN"
        and props_drawn == [],
        f"controls={controls} props={props_drawn}",
    )
    removed = (
        mapping.remove_at(scene, draft_index)
        if added and hasattr(mapping, "remove_at")
        else False
    )
    check(
        "Remove deletes the selected mapping row",
        removed and props.link_of(scene, renamed_source) is None,
        f"removed={removed}",
    )
    mapping.unlink(scene, "L_Ankle")

    # S4: a hover overlay names the bone under the pointer, so nobody maps blind.
    # The draw handler only runs in an interactive viewport; what is pinned here
    # is the naming rule, the empty default and the clear on finish — the three
    # ways this rots silently while every screenshot keeps looking right.
    check(
        "a hovered capture bone is labelled with its own name",
        mapping._hover_text(armature, "L_Ankle") == "L_Ankle",
        mapping._hover_text(armature, "L_Ankle"),
    )
    check(
        "a hovered rig control carries its object's name",
        mapping._hover_text(rig, "hand_ik") == "Test Rig: hand_ik",
        mapping._hover_text(rig, "hand_ik"),
    )
    hidden_pose_bone = rig.pose.bones["hand"]
    hidden_pose_bone.hide = True
    check(
        "a pose-hidden rig bone is excluded from hover candidates",
        "hand" not in {bone.name for bone in mapping._visible_bones(rig)},
    )
    hidden_pose_bone.hide = False
    hidden_bone_collection = rig.data.collections.new("Hidden Hover Probe")
    hidden_bone_collection.assign(rig.data.bones["hand"])
    hidden_bone_collection.is_visible = False
    check(
        "a bone in a hidden collection is excluded from hover candidates",
        "hand" not in {bone.name for bone in mapping._visible_bones(rig)},
    )
    hidden_bone_collection.unassign(rig.data.bones["hand"])
    rig.data.collections.remove(hidden_bone_collection)
    # The capture and rig can sit close together in one viewport. Choosing the
    # first armature that falls inside the generous pick radius makes the
    # capture steal the pointer even when the ray is closer to a rig control.
    class BoneCollection(dict):
        def __iter__(self):
            return iter(self.values())

    visible_collection = types.SimpleNamespace(is_visible_effectively=True)
    hidden_collection = types.SimpleNamespace(is_visible_effectively=False)
    hover_source = types.SimpleNamespace(
        name="Hover Capture",
        matrix_world=mathutils.Matrix.Identity(4),
        data=types.SimpleNamespace(
            bones=BoneCollection(
                CaptureBone=types.SimpleNamespace(
                    name="CaptureBone",
                    head_local=mathutils.Vector((0.0, 0.0, 0.0)),
                    tail_local=mathutils.Vector((0.0, 0.0, 2.0)),
                    hide=False,
                    collections=(),
                )
            )
        ),
        pose=types.SimpleNamespace(
            bones=BoneCollection(
                CaptureBone=types.SimpleNamespace(hide=False),
            )
        ),
    )
    hover_rig = types.SimpleNamespace(
        type="ARMATURE",
        name="Target Rig",
        matrix_world=mathutils.Matrix.Identity(4),
        data=types.SimpleNamespace(
            bones=BoneCollection(
                Foot_CTRL=types.SimpleNamespace(
                    name="Foot_CTRL",
                    head_local=mathutils.Vector((0.15, 0.0, 0.0)),
                    tail_local=mathutils.Vector((0.15, 0.0, 2.0)),
                    hide=False,
                    collections=(visible_collection,),
                ),
                HiddenPose=types.SimpleNamespace(
                    name="HiddenPose",
                    head_local=mathutils.Vector((0.08, 0.0, 0.0)),
                    tail_local=mathutils.Vector((0.08, 0.0, 2.0)),
                    hide=False,
                    collections=(visible_collection,),
                ),
                HiddenCollection=types.SimpleNamespace(
                    name="HiddenCollection",
                    head_local=mathutils.Vector((0.09, 0.0, 0.0)),
                    tail_local=mathutils.Vector((0.09, 0.0, 2.0)),
                    hide=False,
                    collections=(hidden_collection,),
                ),
            )
        ),
        pose=types.SimpleNamespace(
            bones=BoneCollection(
                Foot_CTRL=types.SimpleNamespace(hide=False),
                HiddenPose=types.SimpleNamespace(hide=True),
                HiddenCollection=types.SimpleNamespace(hide=False),
            )
        ),
    )
    source_armature = mapping.preview.source_armature
    ray = mapping._ray
    mapping.preview.source_armature = lambda: hover_source
    # A ray carries its region too: the hover overlay paints only into the
    # viewport the modal measured, and these stubs stand in for a pointer there.
    mapping._ray = lambda *_args: (
        mathutils.Vector((0.09, -5.0, 1.0)),
        mathutils.Vector((0.0, 1.0, 0.0)),
        None,
    )
    try:
        rig_hover = mapping._hover_at(
            types.SimpleNamespace(target_rig=hover_rig), None, 0, 0
        )
        mapping._ray = lambda *_args: (
            mathutils.Vector((0.01, -5.0, 1.0)),
            mathutils.Vector((0.0, 1.0, 0.0)),
            None,
        )
        capture_hover = mapping._hover_at(
            types.SimpleNamespace(target_rig=hover_rig), None, 0, 0
        )
        hover_rig.data.bones["HiddenEdit"] = types.SimpleNamespace(
            name="HiddenEdit",
            head_local=mathutils.Vector((0.09, 0.0, 0.0)),
            tail_local=mathutils.Vector((0.09, 0.0, 2.0)),
            hide=True,
            collections=(visible_collection,),
        )
        hover_rig.pose.bones["HiddenEdit"] = types.SimpleNamespace(hide=False)
        hover_rig.mode = "EDIT"
        hover_rig.data.bones["HiddenPose"].head_local = mathutils.Vector(
            (5.0, 0.0, 0.0)
        )
        hover_rig.data.bones["HiddenPose"].tail_local = mathutils.Vector(
            (5.0, 0.0, 2.0)
        )
        mapping._ray = lambda *_args: (
            mathutils.Vector((0.09, -5.0, 1.0)),
            mathutils.Vector((0.0, 1.0, 0.0)),
            None,
        )
        edit_hover = mapping._hover_at(
            types.SimpleNamespace(target_rig=hover_rig), None, 0, 0
        )
        hover_rig.mode = "OBJECT"
    finally:
        mapping._ray = ray
        mapping.preview.source_armature = source_armature
    check(
        "the nearer rig control is labelled instead of a nearby capture bone",
        rig_hover is not None and rig_hover[0] == "Target Rig: Foot_CTRL",
        repr(rig_hover),
    )
    check(
        "the nearer capture bone still wins over a nearby rig control",
        capture_hover is not None and capture_hover[0] == "CaptureBone",
        repr(capture_hover),
    )
    check(
        "a bone hidden in Edit Mode is not labelled while the rig is edited",
        edit_hover is not None and edit_hover[0] == "Target Rig: Foot_CTRL",
        repr(edit_hover),
    )
    check(
        "nothing is labelled until a bone is under the pointer",
        mapping._track_hover(scene, None, 0, 0) is False and mapping._HOVER["label"] == "",
        mapping._HOVER["label"],
    )
    check(
        "the hover overlay's draw handler is registered with the add-on",
        mapping._HOVER_HANDLE is not None,
    )
    # The failure that made this whole overlay draw nothing on a real screen:
    # a handler is registered on the space *type* and Blender calls it with
    # exactly the stored args tuple (measured on 5.2.3 -- ``args=()`` reaches a
    # callback declared with no parameters, and a signature asking for more gets
    # none). A handler that raises TypeError dies on every redraw, Blender
    # swallows it, and the animator just sees no text forever. Headless never
    # draws, so this is the only way to pin the calling contract.
    mapping._HOVER["label"] = "L_Ankle"
    mapping._HOVER["point"] = mathutils.Vector((0.0, 0.0, 0.0))
    try:
        mapping._draw_hover()
        survived = True
    except Exception:  # noqa: BLE001 - that is exactly the failure being pinned
        survived = False
    check(
        "the draw handler takes the zero arguments a draw handler sends",
        survived,
    )
    # The handler also runs for every 3D view of every window, so it paints only
    # into the region the modal last measured the pointer in. In ``--background``
    # no modal ever sets one, so nothing is drawn at all — the same refusal,
    # checked.
    check(
        "the overlay paints nothing without a measured region",
        mapping._hover_region() is None and mapping._HOVER["region"] is None,
    )
    # Window-relative pointer coordinates are not region-relative, and the
    # projection helpers want the region's own origin. Off by the region's
    # position, a pick lands on the wrong bone.
    check(
        "pointer coordinates are converted from window to region space",
        mapping._region_local(types.SimpleNamespace(x=120, y=60), 300, 200) == (180, 140),
    )
    mapping._clear_hover()
    check(
        "the popup lists the empties in the file",
        any(identifier.startswith("EMPTY:ctrl_hand:") for identifier, _ in choices),
        str(choices),
    )
    check(
        "the panel counts the controls it can offer",
        mapping.available(scene) == len(choices) and mapping.available(scene) >= 2,
        f"{mapping.available(scene)} vs {len(choices)}",
    )
    check(
        "a ready picker reports no blockage",
        mapping.problem(scene) == "",
        mapping.problem(scene),
    )
    # The enum callback must not depend on the context Blender hands it: the
    # list is frozen when the popup opens and read back as-is from there.
    mapping._refresh_choices(scene)
    served = mapping._items(None, types.SimpleNamespace())
    check(
        "the popup serves its frozen list without a context",
        [identifier for identifier, _label, _desc in served]
        == [identifier for identifier, _ in choices],
        str(served),
    )
    check(
        "the frozen list survives a context that resolves no scene",
        any(identifier.startswith("BONE:Test Rig:hand_ik") for identifier, _, _ in served)
        and all(identifier != mapping._NO_CHOICE for identifier, _, _ in served),
        str(served),
    )
    # The trap that kept the popup empty: with ``from __future__ import
    # annotations`` the property annotation is a string, and Blender evaluates
    # it in a namespace without this module's globals, so the lambda's call to
    # ``_items`` raised NameError at draw time and Blender drew no rows.
    annotation = mapping.AIMATION_OT_pick_target.__annotations__["choice"]
    check(
        "the picker's enum annotation is not a postponed string",
        not isinstance(annotation, str),
        type(annotation).__name__,
    )
    items_callback = (
        annotation.keywords.get("items") if not isinstance(annotation, str) else None
    )
    resolved = items_callback(None, types.SimpleNamespace()) if items_callback else []
    check(
        "the enum callback Blender holds resolves _items in real globals",
        len(resolved) == len(choices),
        f"{len(resolved)} vs {len(choices)}",
    )
    kept_rig, scene.target_rig = scene.target_rig, None
    # Without a rig mapping cannot start, but an empty is still a legal target:
    # the count says what the popup would list, the message says what blocks
    # the session, and neither pretends the other.
    check(
        "the panel names a missing target rig instead of showing nothing",
        "rig" in mapping.problem(scene).lower() and mapping.available(scene) == 1,
        f"{mapping.problem(scene)} / {mapping.available(scene)}",
    )
    scene.target_rig = kept_rig

    scene.mapping_pending = "L_Ankle"
    mapping.refresh_colours(scene)
    check(
        "the bone awaiting its control turns amber",
        near(armature.data.bones["L_Ankle"].color.custom.normal, mapping.PENDING),
    )

    mapping.link(scene, "L_Ankle", "BONE", "Test Rig", "hand_ik")
    scene.mapping_pending = ""
    mapping.refresh_colours(scene)
    check(
        "a linked bone turns green",
        near(armature.data.bones["L_Ankle"].color.custom.normal, mapping.GREEN),
    )
    stored = props.link_of(scene, "L_Ankle")
    check(
        "the link is stored by source bone name",
        stored is not None
        and (stored.kind, stored.object, stored.target_bone) == ("BONE", "Test Rig", "hand_ik"),
    )
    scene.mapping_pending = "L_Ankle"
    labels = [label for _identifier, label in mapping.build_choices(scene)]
    check("a mapped bone offers to remove its link", "Remove link" in labels, str(labels))
    scene.mapping_pending = ""
    check("a resolvable link is not reported missing", mapping.unresolved(scene) == 0)

    # A link names a control, not an object pointer: reloading another capture
    # must repaint it on the skeleton that is showing now (S7).
    scene.capture_index = 0
    preview._deferred_load()
    reloaded = preview.source_armature()
    check("the mapping survives a capture reload", props.link_of(scene, "L_Ankle") is not None)
    check(
        "a link repaints green on the reloaded skeleton",
        reloaded is not None
        and near(reloaded.data.bones["L_Ankle"].color.custom.normal, mapping.GREEN),
    )

    check("a link can be removed", mapping.unlink(scene, "L_Ankle"))
    check(
        "an unlinked bone returns to grey",
        reloaded is not None
        and near(reloaded.data.bones["L_Ankle"].color.custom.normal, mapping.GREY),
    )
    check("unlinking a missing link fails", not mapping.unlink(scene, "L_Ankle"))

    mapping.link(scene, "Main", "EMPTY", "ghost_control")
    check("a link to a vanished control is counted", mapping.unresolved(scene) == 1)
    check(
        "a link to a vanished control is not painted green",
        reloaded is not None
        and not near(reloaded.data.bones["Main"].color.custom.normal, mapping.GREEN),
    )
    mapping.unlink(scene, "Main")

    mapping._HOVER["label"] = "L_Ankle"
    mapping._HOVER["point"] = mathutils.Vector((0.0, 0.0, 0.0))
    mapping.finish(scene)
    check(
        "finishing mapping gives the viewport back",
        scene.mapping_active is False
        and scene.objects.get(props.SOURCE_NAME) is None,
        str([obj.name for obj in scene.objects]),
    )
    check(
        "the capture goes home to its own scene",
        bpy.data.scenes[props.CAPTURE_SCENE].objects.get(props.SOURCE_NAME) is not None,
    )
    check(
        "finishing mapping returns the capture to the pose",
        reloaded.data.pose_position == "POSE",
        reloaded.data.pose_position,
    )
    check(
        "finishing mapping clears the hover label",
        mapping._HOVER["label"] == ""
        and mapping._HOVER["point"] is None
        and mapping._HOVER["region"] is None,
        mapping._HOVER["label"],
    )
    check(
        "the rig never left the animator's scene",
        rig.name in scene.objects
        and bpy.data.scenes[props.CAPTURE_SCENE].objects.get(rig.name) is None,
        f"capture_scene={bpy.data.scenes[props.CAPTURE_SCENE].objects.get(rig.name)}",
    )
    check(
        "the rig's own pose mode comes back with it",
        rig.data.pose_position == "POSE",
        rig.data.pose_position,
    )
    check(
        "the mapping operators are registered",
        registered("map_bones") and registered("pick_target") and registered("finish_mapping"),
    )
    # Headless cannot invoke a modal (the operator call is invalid without a
    # window manager), so the refusal condition is exercised directly: no
    # window, a window on another scene, and the animator's own window.
    check(
        "the map modal refuses a call with no window",
        "viewport"
        in (mapping._refusal(types.SimpleNamespace(scene=scene, window=None)) or ""),
    )
    check(
        "the map modal refuses a window showing another scene",
        "scene"
        in (
            mapping._refusal(
                types.SimpleNamespace(
                    scene=scene, window=types.SimpleNamespace(scene=capture_scene)
                )
            )
            or ""
        ).lower(),
    )
    check(
        "the map modal accepts the animator's own viewport",
        mapping._refusal(
            types.SimpleNamespace(
                scene=scene, window=types.SimpleNamespace(scene=scene)
            )
        )
        is None,
    )

    # -- S5/S6: the transpose bake ------------------------------------------ #
    # A bake fixture needs real motion: `c_other.fbx` keys identity rotations, so
    # nothing would move and "the pose arrived" would pass on a bake that wrote
    # nothing at all. `b_take.fbx` spins every joint 0 / 45 / 90 degrees.
    ok, message = preview.load_capture(scene, "b_take.fbx", str(folder))
    check("the bake fixture loads a capture with motion", ok, message)
    source = preview.source_armature()
    check(
        "the bake reads the frames the capture actually keys",
        source is not None and transpose.keyed_frames(source) == (0, 10, 20),
        str(None if source is None else transpose.keyed_frames(source)),
    )

    # Two rigs, for two different claims:
    #   * `twin` shares the capture's armature data, so its rest matrices are the
    #     capture's and the offset O is the identity — the baked pose must equal
    #     the capture's, component for component.
    #   * `mirror` has deliberately different rest orientations, so O is real:
    #     the capture's *rest* pose must still land exactly on the rig's rest
    #     pose (an identity basis at that frame), and the motion must transfer
    #     unchanged.
    twin = bpy.data.objects.new("Twin Rig", source.data)
    scene.collection.objects.link(twin)

    mirror_data = bpy.data.armatures.new("Mirror Rig")
    mirror = bpy.data.objects.new("Mirror Rig", mirror_data)
    scene.collection.objects.link(mirror)
    bpy.context.view_layer.objects.active = mirror
    bpy.ops.object.mode_set(mode="EDIT")
    mirror_main = mirror_data.edit_bones.new("Main")
    mirror_main.head = (0.0, 0.0, 0.0)
    mirror_main.tail = (30.0, 0.0, 0.0)
    mirror_pelvis = mirror_data.edit_bones.new("Pelvis")
    mirror_pelvis.head = (30.0, 0.0, 0.0)
    mirror_pelvis.tail = (60.0, 0.0, 0.0)
    mirror_pelvis.parent = mirror_main
    mirror_ankle = mirror_data.edit_bones.new("L_Ankle")
    mirror_ankle.head = (60.0, 0.0, 0.0)
    mirror_ankle.tail = (70.0, 0.0, 10.0)
    mirror_ankle.parent = mirror_pelvis
    for spare in ("shin_ik", "ik_carrier"):
        spare_bone = mirror_data.edit_bones.new(spare)
        spare_bone.head = (20.0, 0.0, 0.0)
        spare_bone.tail = (20.0, 10.0, 0.0)
    bpy.ops.object.mode_set(mode="OBJECT")

    # S9: every reason the bake cannot run is named before the button is pressed.
    check(
        "the bake refuses a context with no scene, by name",
        "scene" in transpose.problem(None).lower(),
        transpose.problem(None),
    )
    kept_rig = scene.target_rig
    scene.target_rig = None
    check(
        "the bake refuses without a target rig, by name",
        "rig" in transpose.problem(scene).lower(),
        transpose.problem(scene),
    )
    scene.target_rig = ctrl
    check(
        "the bake refuses a target that is not an armature",
        "not an armature" in transpose.problem(scene),
        transpose.problem(scene),
    )
    scene.target_rig = twin
    check(
        "the bake refuses with nothing mapped",
        "Map at least one" in transpose.problem(scene),
        transpose.problem(scene),
    )
    mapping.link(scene, "Main", "EMPTY", ctrl.name)
    check(
        "the bake refuses a mapping made only of empties",
        "empty object" in transpose.problem(scene),
        transpose.problem(scene),
    )
    scene.mapping_items.clear()
    mapping.link(scene, "L_Ankle", "BONE", twin.name, "ghost_bone")
    check(
        "the bake refuses a link whose control is gone",
        "missing control" in transpose.problem(scene),
        transpose.problem(scene),
    )
    scene.mapping_items.clear()
    mapping.link(scene, "L_Ankle", "BONE", kept_rig.name, "hand_ik")
    check(
        "the bake refuses a link that points at another rig",
        f"not at {twin.name}" in transpose.problem(scene),
        transpose.problem(scene),
    )
    scene.mapping_items.clear()
    mapping.link(scene, "Pelvis", "BONE", twin.name, "Pelvis")
    twin.pose.bones["Pelvis"].rotation_mode = "AXIS_ANGLE"
    check(
        "the bake refuses an axis-angle control, by name",
        "axis-angle" in transpose.problem(scene),
        transpose.problem(scene),
    )
    twin.pose.bones["Pelvis"].rotation_mode = "QUATERNION"
    mapping.link(scene, "L_Ankle", "BONE", twin.name, "Pelvis")
    check(
        "the bake refuses two links driving one control",
        "both drive" in transpose.problem(scene),
        transpose.problem(scene),
    )
    scene.mapping_items.clear()
    source[props.SOURCE_MARKER] = False
    check(
        "the bake refuses without a loaded capture, by name",
        "No capture" in transpose.problem(scene),
        transpose.problem(scene),
    )
    source[props.SOURCE_MARKER] = True

    # S6: the mode a *new* link starts in, and the animator's choice surviving a
    # re-pick of the same control.
    mapping.link(scene, "Main", "BONE", twin.name, "Main")
    check(
        "a capture root link starts in POSITION mode",
        props.link_of(scene, "Main").mode == "POSITION",
        props.link_of(scene, "Main").mode,
    )
    mapping.link(scene, "Pelvis", "BONE", twin.name, "Pelvis")
    check(
        "an FK link starts in ROTATION mode",
        props.link_of(scene, "Pelvis").mode == "ROTATION",
        props.link_of(scene, "Pelvis").mode,
    )
    # Real rigs put the constraint on the shin and point it at the control the
    # animator picks, so both ends of that relation count as IK.
    ik = mirror.pose.bones["ik_carrier"].constraints.new("IK")
    ik.target = mirror
    ik.subtarget = "shin_ik"
    mapping.link(scene, "L_Ankle", "BONE", mirror.name, "shin_ik")
    check(
        "a control an IK chain reaches for starts in FULL mode",
        props.link_of(scene, "L_Ankle").mode == "FULL",
        props.link_of(scene, "L_Ankle").mode,
    )
    mapping.link(scene, "L_Ankle", "BONE", mirror.name, "ik_carrier")
    check(
        "a control carrying an IK constraint starts in FULL mode",
        props.link_of(scene, "L_Ankle").mode == "FULL",
        props.link_of(scene, "L_Ankle").mode,
    )
    props.link_of(scene, "L_Ankle").mode = "ROTATION"
    mapping.link(scene, "L_Ankle", "BONE", mirror.name, "ik_carrier")
    check(
        "re-picking the same control keeps the animator's mode",
        props.link_of(scene, "L_Ankle").mode == "ROTATION",
        props.link_of(scene, "L_Ankle").mode,
    )
    mirror.pose.bones["ik_carrier"].constraints.remove(ik)

    # S5: the bake onto the twin. O is the identity here, so every baked local
    # rotation must be the capture's own.
    scene.mapping_items.clear()
    scene.target_rig = twin
    mapping.link(scene, "Main", "BONE", twin.name, "Main")
    mapping.link(scene, "Pelvis", "BONE", twin.name, "Pelvis")
    mapping.link(scene, "L_Ankle", "BONE", twin.name, "L_Ankle")
    # A rig that already carries animation: replacing its action must not throw
    # the animator's work away.
    twin.pose.bones["Main"].keyframe_insert("location", frame=5)
    previous = twin.animation_data.action
    # A capture left in bind pose — exactly what a mapping session does — must
    # still bake the animation, and must come back in the mode it was in.
    source.data.pose_position = "REST"
    pose_before_bake = source.data.pose_position
    ok, message = transpose.bake(scene)
    check("the bake keys the capture onto the rig", ok, message)
    fresh = twin.animation_data.action if twin.animation_data else None
    check(
        "the bake names its action after the rig",
        fresh is not None and fresh.name == "Twin Rig Transposed",
        str(None if fresh is None else fresh.name),
    )
    check(
        "the previous action is kept, not destroyed",
        previous is not None
        and bpy.data.actions.get(previous.name) is previous
        and previous.use_fake_user is True,
        str(previous),
    )
    check(
        "the rig plays the baked action, not the old one",
        fresh is not None and fresh is not previous,
    )
    check(
        "the bake leaves the capture in the pose it samples",
        source.data.pose_position == "POSE",
        f"{pose_before_bake} -> {source.data.pose_position}",
    )
    check(
        "the bake keys only the frames the capture keys",
        fresh is not None
        and key_frames(fresh, 'pose.bones["Pelvis"].rotation_quaternion') == {0, 10, 20},
        str(
            None
            if fresh is None
            else sorted(key_frames(fresh, 'pose.bones["Pelvis"].rotation_quaternion'))
        ),
    )
    check(
        "every baked key is BEZIER",
        fresh is not None and interpolations(fresh) == {"BEZIER"},
        str(None if fresh is None else sorted(interpolations(fresh))),
    )
    original = source.animation_data.action
    for bone in ("Pelvis", "L_Ankle"):
        path = f'pose.bones["{bone}"].rotation_quaternion'
        baked = channel_values(fresh, path) if fresh is not None else {}
        captured = channel_values(original, path)
        check(
            f"the twin's baked {bone} carries the capture's rotation",
            bool(baked)
            and all(same_rotation(baked, captured, frame) for frame in (0, 10, 20)),
            f"{sample(baked, 10) if baked else None} vs {sample(captured, 10)}",
        )
    check(
        "the capture's rest frame bakes an identity basis",
        fresh is not None
        and same_quaternion(
            sample(channel_values(fresh, 'pose.bones["Pelvis"].rotation_quaternion'), 0),
            (1.0, 0.0, 0.0, 0.0),
        ),
    )
    root_location = (
        channel_values(fresh, 'pose.bones["Main"].location') if fresh is not None else {}
    )
    check(
        "a root link keys position and never rotation",
        bool(root_location)
        and fresh is not None
        and not channel_values(fresh, 'pose.bones["Main"].rotation_quaternion'),
        str(sorted(root_location)),
    )
    check(
        "the root's keys land on the capture's frames too",
        fresh is not None and key_frames(fresh, 'pose.bones["Main"].location') == {0, 10, 20},
        str(
            None
            if fresh is None
            else sorted(key_frames(fresh, 'pose.bones["Main"].location'))
        ),
    )
    check(
        "an FK link keys rotation and never position",
        fresh is not None
        and bool(channel_values(fresh, 'pose.bones["Pelvis"].rotation_quaternion'))
        and not channel_values(fresh, 'pose.bones["Pelvis"].location'),
    )

    # S5/S6 on a rig whose bind pose differs: this is what O is for.
    scene.mapping_items.clear()
    scene.target_rig = mirror
    mapping.link(scene, "Main", "BONE", mirror.name, "Main")
    mapping.link(scene, "Pelvis", "BONE", mirror.name, "Pelvis")
    mapping.link(scene, "L_Ankle", "BONE", mirror.name, "L_Ankle")
    # An unmapped control the animator had posed by hand before pressing the
    # button: the bake must leave it exactly as it was (S5).
    untouched = (math.cos(math.radians(15.0)), 0.0, 0.0, math.sin(math.radians(15.0)))
    mirror.pose.bones["shin_ik"].rotation_mode = "QUATERNION"
    mirror.pose.bones["shin_ik"].rotation_quaternion = untouched
    ok, message = transpose.bake(scene)
    check("the bake works onto a rig whose rest pose differs", ok, message)
    mirrored = mirror.animation_data.action if mirror.animation_data else None
    rest_landed = True
    for bone in ("Pelvis", "L_Ankle"):
        path = f'pose.bones["{bone}"].rotation_quaternion'
        channels = channel_values(mirrored, path) if mirrored is not None else {}
        rest_landed = rest_landed and bool(channels) and same_quaternion(
            sample(channels, 0), (1.0, 0.0, 0.0, 0.0)
        )
    check(
        "the capture's rest pose lands exactly on the other rig's rest pose",
        rest_landed,
    )
    mirror_root = (
        channel_values(mirrored, 'pose.bones["Main"].location')
        if mirrored is not None
        else {}
    )
    check(
        "the other rig's root sits at its own rest position on that frame",
        bool(mirror_root) and sample(mirror_root, 0) == (0.0, 0.0, 0.0),
        str(sample(mirror_root, 0) if mirror_root else None),
    )
    check(
        "an unmapped control keeps the pose it had before the bake",
        all(
            abs(a - b) <= 1e-5
            for a, b in zip(
                tuple(mirror.pose.bones["shin_ik"].rotation_quaternion),
                untouched,
                strict=True,
            )
        ),
        str(tuple(mirror.pose.bones["shin_ik"].rotation_quaternion)),
    )
    check(
        "an unmapped control is not keyed by the bake",
        mirrored is not None
        and not channel_values(mirrored, 'pose.bones["shin_ik"].rotation_quaternion'),
    )

    # The motion, not the bind. The evaluated pose of either scene is not
    # dependable in --background (the first read lags and later ones can freeze —
    # the same reason the capture's motion is pinned on the fcurves), so the claim
    # is proven where it is exact: on the channels. Writing T = S·O through
    # Blender's pose relation reduces it to
    #
    #     B_target(f) = O⁻¹ · B_source(f) · O,   O = R_source_rest⁻¹ · R_target_rest
    #
    # — the capture's basis, conjugated by the link's own offset. With the twin
    # (O = identity) that is plain equality, which the checks above prove; here
    # the bind differs, so the conjugation is what has to hold.
    convert = mirror.matrix_world.inverted() @ source.matrix_world

    def rest_rotation(pose_bone, space=None):
        rest = pose_bone.bone.matrix_local
        return (space @ rest if space is not None else rest).to_quaternion()

    for bone in ("Pelvis", "L_Ankle"):
        path = f'pose.bones["{bone}"].rotation_quaternion'
        link_offset = rest_rotation(source.pose.bones[bone], convert).inverted() @ (
            rest_rotation(mirror.pose.bones[bone])
        )
        baked = channel_values(mirrored, path) if mirrored is not None else {}
        captured = channel_values(original, path)

        def expected(frame, offset=link_offset, channels=captured):
            return tuple(
                offset.inverted() @ mathutils.Quaternion(sample(channels, frame)) @ offset
            )

        check(
            f"the other rig's {bone} carries the capture's pose turned by its own bind",
            bool(baked)
            and all(
                same_quaternion(sample(baked, frame), expected(frame)) for frame in (10, 20)
            ),
            f"{sample(baked, 10) if baked else None} vs {expected(10)}",
        )
        # The fixture has to be able to fail: if the offset commuted with the
        # capture's rotation the conjugation would be the identity, and the check
        # above would pass on a bake that ignored O entirely.
        check(
            f"the other rig's {bone} bind really turns the basis",
            max(
                abs(left - right)
                for left, right in zip(expected(10), sample(captured, 10), strict=True)
            )
            > 0.1,
            str(expected(10)),
        )
    check("the transpose operator is registered", registered("transpose"))

    # -- S5/S9: a failed bake rolls back the action, the pose, and the action
    # the attempt already built. `_write` creates that action with
    # `keyframe_insert`, so a raise inside it leaves the action hanging off the
    # rig while the caller's own variable is still `None` — the one piece of
    # state a rollback misses if it only trusts that variable.
    scene.mapping_items.clear()
    scene.target_rig = mirror
    mapping.link(scene, "L_Ankle", "BONE", mirror.name, "L_Ankle")
    # A control in AXIS_ANGLE that a POSITION link does not drive rotation on is
    # legal: the bake restores its rotation instead of keying it. Restoring it
    # through `to_euler` is what turned that into a raw Python message.
    props.link_of(scene, "L_Ankle").mode = "POSITION"
    ankle = mirror.pose.bones["L_Ankle"]
    ankle.rotation_mode = "AXIS_ANGLE"
    ankle.rotation_axis_angle = (math.radians(25.0), 0.0, 1.0, 0.0)
    axis_rotation = tuple(ankle.matrix_basis.to_quaternion())
    ok, message = transpose.bake(scene)
    check("an axis-angle control a POSITION link does not drive still bakes", ok, message)
    check(
        "that axis-angle control keeps the rotation it had before the bake",
        same_quaternion(tuple(ankle.matrix_basis.to_quaternion()), axis_rotation),
        str(tuple(ankle.matrix_basis.to_quaternion())),
    )
    ankle.rotation_mode = "QUATERNION"

    # The same promise for a failure inside the write loop itself: the action
    # exists by then, so the rollback has to find it on the rig.
    original_key = transpose.key_channels
    calls: list[int] = []

    def failing_key(target, mode, frame):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("smoke-injected failure")
        return original_key(target, mode, frame)

    def same_basis(left, right) -> bool:
        return (
            max(
                abs(now - then)
                for row_left, row_right in zip(left, right, strict=True)
                for now, then in zip(row_left, row_right, strict=True)
            )
            <= 1e-5
        )

    previous_action = mirror.animation_data.action
    basis_before = {bone.name: bone.matrix_basis.copy() for bone in mirror.pose.bones}
    actions_before = {action.name for action in bpy.data.actions}
    transpose.key_channels = failing_key
    try:
        ok, message = transpose.bake(scene)
    finally:
        transpose.key_channels = original_key
    left_over = {action.name for action in bpy.data.actions} - actions_before
    check(
        "a mid-bake failure reports a named reason",
        not ok and message.startswith("Bake failed:"),
        message,
    )
    check("a mid-bake failure leaves no half-built action", not left_over, str(left_over))
    check(
        "a mid-bake failure puts the previous action back",
        mirror.animation_data.action is previous_action,
    )
    check(
        "a mid-bake failure restores every pose bone",
        all(
            same_basis(bone.matrix_basis, basis_before[bone.name])
            for bone in mirror.pose.bones
        ),
        str([bone.name for bone in mirror.pose.bones]),
    )

    # -- S8: the return bake, from the rig back onto the production skeleton -- #
    # The round trip is the claim. This mirror rig already carries the forward
    # bake of the capture's own motion, so subtracting the very same O has to hand
    # the capture its own poses back: the forward checks prove the conjugation
    # from one side of the formula, these from the other.
    #
    # The fixture has to translate to prove it. A rotation-only link has no
    # translation channel to read on the rig side and `L_Toe` is linked to
    # nothing at all, so a return bake that keys only what the links own hands
    # the animator back a take with its root displacement, its hip height and
    # one bone's animation deleted — and `b_take.fbx`, whose every translation is
    # zero, would pass that bake without a word.
    ok, message = preview.load_capture(scene, "s8_take.fbx", str(folder))
    check("the round trip loads a capture whose joints actually translate", ok, message)
    source = preview.source_armature()
    original = source.animation_data.action
    own = {path: channel_values(original, path) for path in paths_in(original)}

    scene.mapping_items.clear()
    scene.target_rig = twin
    check(
        "the return bake refuses with nothing mapped",
        "Map at least one" in returnbake.problem(scene),
        returnbake.problem(scene),
    )
    mapping.link(scene, "ghost_bone", "BONE", twin.name, "Main")
    check(
        "the return bake names a capture bone the skeleton does not carry",
        "ghost_bone is not in the loaded capture" in returnbake.problem(scene),
        returnbake.problem(scene),
    )
    scene.mapping_items.clear()
    mapping.link(scene, "Pelvis", "BONE", twin.name, "ghost_control")
    check(
        "the return bake names a rig control the armature does not carry",
        f"ghost_control is not in {twin.name}" in returnbake.problem(scene),
        returnbake.problem(scene),
    )
    scene.mapping_items.clear()
    mapping.link(scene, "Pelvis", "BONE", twin.name, "Pelvis")
    # The forward bake refuses axis-angle on the rig control it writes; this
    # direction writes the capture's bone, so the refusal is read from there.
    source.pose.bones["Pelvis"].rotation_mode = "AXIS_ANGLE"
    check(
        "the return bake refuses an axis-angle capture bone, by name",
        "axis-angle" in returnbake.problem(scene),
        returnbake.problem(scene),
    )
    source.pose.bones["Pelvis"].rotation_mode = "QUATERNION"
    rig_animation = twin.animation_data.action
    twin.animation_data.action = None
    check(
        "the return bake refuses a rig with nothing keyed to return",
        "no animation to return" in returnbake.problem(scene),
        returnbake.problem(scene),
    )
    twin.animation_data.action = rig_animation

    scene.mapping_items.clear()
    scene.target_rig = mirror
    mapping.link(scene, "Main", "BONE", mirror.name, "Main")
    mapping.link(scene, "Pelvis", "BONE", mirror.name, "Pelvis")
    mapping.link(scene, "L_Ankle", "BONE", mirror.name, "L_Ankle")
    export_module = getattr(addon, "export", None)
    check(
        "the app-compatible sparse FBX export operator is registered",
        registered("export_fbx"),
    )
    check(
        "FBX export refuses the original capture until Return has run",
        export_module is not None
        and "return" in export_module.problem(scene).lower(),
        "the export must not silently ship the unedited capture",
    )
    unreturned_path = folder / "must_not_export_original.fbx"
    if export_module is None:
        unreturned_ok, unreturned_message = False, "Export module is missing"
    else:
        unreturned_ok, unreturned_message = export_module.export_fbx(
            scene, unreturned_path
        )
    check(
        "a refused export writes no file before Return",
        not unreturned_ok
        and "return" in unreturned_message.lower()
        and not unreturned_path.exists(),
        unreturned_message,
    )
    ok, message = transpose.bake(scene)
    check("the round trip starts from a fresh forward bake", ok, message)
    rig_frames = transpose.keyed_frames(mirror)
    captured = {
        bone: channel_values(original, f'pose.bones["{bone}"].rotation_quaternion')
        for bone in ("Pelvis", "L_Ankle")
    }
    production = [
        (bone.name, None if bone.parent is None else bone.parent.name)
        for bone in source.data.bones
    ]
    playhead = scene.frame_current
    ok, message = returnbake.bake(scene)
    check(
        "the return bake writes the rig's animation onto the production skeleton",
        ok,
        message,
    )
    returned = source.animation_data.action if source.animation_data else None
    check(
        "the return bake names its action after the production skeleton",
        returned is not None and returned.name.startswith(f"{source.name} Returned"),
        str(None if returned is None else returned.name),
    )
    check(
        "the return bake puts the animator's playhead back",
        scene.frame_current == playhead,
        f"{playhead} -> {scene.frame_current}",
    )
    check(
        "the return bake keys only the frames the rig itself keys",
        returned is not None
        and rig_frames == (0, 10, 20)
        and key_frames(returned, 'pose.bones["Pelvis"].rotation_quaternion') == {0, 10, 20},
        f"{rig_frames} / "
        + str(
            None
            if returned is None
            else sorted(key_frames(returned, 'pose.bones["Pelvis"].rotation_quaternion'))
        ),
    )
    check(
        "every returned key is CONSTANT, so no frame is invented on the way out",
        returned is not None and interpolations(returned) == {"CONSTANT"},
        str(None if returned is None else sorted(interpolations(returned))),
    )
    for bone in ("Pelvis", "L_Ankle"):
        path = f'pose.bones["{bone}"].rotation_quaternion'
        back = channel_values(returned, path) if returned is not None else {}
        check(
            f"the round trip hands the production skeleton its own {bone} back",
            bool(back)
            and all(same_rotation(back, captured[bone], frame) for frame in (0, 10, 20)),
            f"{sample(back, 10) if back else None} vs {sample(captured[bone], 10)}",
        )

    # A rotation link cannot carry a translation and an unlinked bone is not
    # driven at all, so the return bake has to keep the capture's own curves for
    # everything the links do not own. Dropping them is silent: the action still
    # plays, it just plays a different take.
    returned_paths = set(paths_in(returned)) if returned is not None else set()
    missing = sorted(set(own) - returned_paths)
    check(
        "the return bake gives the capture back every channel the links do not own",
        not missing,
        ", ".join(missing),
    )
    drifted = {}
    for path, curves in own.items():
        back = channel_values(returned, path) if returned is not None else {}
        for frame in (0, 10, 20):
            before = sample(curves, frame)
            after = sample(back, frame) if back else ()
            if len(before) != len(after) or any(
                abs(a - b) > 1e-3 for a, b in zip(before, after, strict=True)
            ):
                drifted[path] = f"frame {frame}: {before} returned as {after}"
                break
    check(
        "an unedited round trip hands the capture its own animation back, value for value",
        not drifted,
        str(drifted),
    )
    check(
        "a root link returns position and leaves the capture's own rotation alone",
        returned is not None
        and bool(channel_values(returned, 'pose.bones["Main"].location'))
        and bool(channel_values(returned, 'pose.bones["Main"].rotation_quaternion'))
        and not channel_values(returned, 'pose.bones["Main"].rotation_euler'),
    )
    check(
        "the return bake leaves the production skeleton's names and hierarchy intact",
        [
            (bone.name, None if bone.parent is None else bone.parent.name)
            for bone in source.data.bones
        ]
        == production,
    )
    check(
        "the production skeleton keeps its Main root",
        "Main" in source.data.bones and source.data.bones["Main"].parent is None,
    )
    check(
        "the return bake writes the armature the capture was imported into",
        preview.source_armature() is source,
    )
    check(
        "Return marks the current capture action as exportable",
        returned is not None
        and bool(returned.get("aimation_transpose_returned", False)),
        str(None if returned is None else returned.name),
    )
    export_path = folder / "s8_take_refined.fbx"
    expected_export = (
        export_module.build_state(scene) if export_module is not None else None
    )
    if registered("export_fbx"):
        export_result = bpy.ops.aimation.export_fbx(filepath=str(export_path))
        wrote_export = "FINISHED" in export_result and export_path.is_file()
    else:
        export_result = {"CANCELLED"}
        wrote_export = False
    check(
        "Export FBX writes the returned animation through the shared writer",
        wrote_export,
        str(export_result),
    )
    bridge_payload = folder / "s8_bridge_payload.json"
    if wrote_export:
        bridge_command = [
            bpy.app.binary_path,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(REPO / "aimation_actor" / "adapters" / "io" / "fbx" / "blender_import.py"),
            "--",
            str(export_path),
            str(bridge_payload),
        ]
        bridge_process = subprocess.run(
            bridge_command,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    else:
        bridge_process = None
    reimported_export = (
        state_from_payload(json.loads(bridge_payload.read_text(encoding="utf-8")))
        if bridge_process is not None
        and bridge_process.returncode == 0
        and bridge_payload.is_file()
        else None
    )
    check(
        "the exported FBX re-imports through the application's Blender bridge",
        reimported_export is not None,
        ""
        if bridge_process is None
        else bridge_process.stderr[-1200:],
    )
    if expected_export is not None and reimported_export is not None:
        expected_hierarchy = [
            (joint.name, joint.parent) for joint in expected_export.skeleton.joints
        ]
        actual_hierarchy = [
            (joint.name, joint.parent) for joint in reimported_export.skeleton.joints
        ]
        actual_joints = {
            joint.name: joint for joint in reimported_export.skeleton.joints
        }
        max_rest_delta = max(
            (
                math.sqrt(
                    (joint.rest_translation.x - actual_joints[joint.name].rest_translation.x)
                    ** 2
                    + (
                        joint.rest_translation.y
                        - actual_joints[joint.name].rest_translation.y
                    )
                    ** 2
                    + (
                        joint.rest_translation.z
                        - actual_joints[joint.name].rest_translation.z
                    )
                    ** 2
                )
                for joint in expected_export.skeleton.joints
            ),
            default=0.0,
        )
        check(
            "the exported FBX keeps names, hierarchy, rest offsets, and Main",
            actual_hierarchy == expected_hierarchy
            and reimported_export.skeleton.root().name == "Main"
            and max_rest_delta <= 1e-3,
            f"{actual_hierarchy}; max rest delta={max_rest_delta} cm",
        )
        expected_frames = tuple(row.frame for row in expected_export.keyframes)
        actual_frames = tuple(row.frame for row in reimported_export.keyframes)
        check(
            "the exported FBX keeps the exact sparse keyframes",
            actual_frames == expected_frames == (0, 10, 20),
            f"{actual_frames} != {expected_frames}",
        )
        check(
            "the exported FBX keeps the capture frame rate",
            abs(expected_export.fps - reimported_export.fps) <= 1e-6,
            f"{expected_export.fps} != {reimported_export.fps}",
        )
        max_translation_delta = 0.0
        max_rotation_delta = 0.0
        for expected_frame, actual_frame in zip(
            expected_export.keyframes, reimported_export.keyframes, strict=True
        ):
            for name in expected_export.skeleton.names():
                expected_pose = expected_frame.pose[name]
                actual_pose = actual_frame.pose[name]
                max_translation_delta = max(
                    max_translation_delta,
                    math.sqrt(
                        (expected_pose.translation.x - actual_pose.translation.x) ** 2
                        + (expected_pose.translation.y - actual_pose.translation.y) ** 2
                        + (expected_pose.translation.z - actual_pose.translation.z) ** 2
                    ),
                )
                expected_quaternion = (
                    expected_pose.rotation.w,
                    expected_pose.rotation.x,
                    expected_pose.rotation.y,
                    expected_pose.rotation.z,
                )
                actual_quaternion = (
                    actual_pose.rotation.w,
                    actual_pose.rotation.x,
                    actual_pose.rotation.y,
                    actual_pose.rotation.z,
                )
                direct = max(
                    abs(left - right)
                    for left, right in zip(
                        expected_quaternion, actual_quaternion, strict=True
                    )
                )
                flipped = max(
                    abs(left + right)
                    for left, right in zip(
                        expected_quaternion, actual_quaternion, strict=True
                    )
                )
                max_rotation_delta = max(
                    max_rotation_delta, min(direct, flipped)
                )
        check(
            "the bridge sees exported domain poses without convention drift",
            max_translation_delta <= 1e-3 and max_rotation_delta <= 5e-4,
            f"translation={max_translation_delta} cm, quaternion={max_rotation_delta}",
        )
    adapter_class = export_module._application_adapter().BlenderFbxAdapter
    original_save = adapter_class.save
    failed_export_path = folder / "writer_failure.fbx"

    def failing_writer(self, state, path):
        Path(path).write_bytes(b"partial FBX")
        raise RuntimeError("smoke-injected writer failure")

    adapter_class.save = failing_writer
    try:
        failed_export_ok, failed_export_message = export_module.export_fbx(
            scene, failed_export_path
        )
    finally:
        adapter_class.save = original_save
    check(
        "a failed export removes its partial temporary file and leaves no output",
        not failed_export_ok
        and failed_export_message.startswith("FBX export failed:")
        and not failed_export_path.exists()
        and not list(folder.glob(".writer_failure.*.fbx")),
        failed_export_message,
    )

    # The animator re-exports over the previous pass, and the output folder
    # holds other files: the atomic write must replace only its own target (S9).
    reused_path = folder / "reused_refined.fbx"
    reused_path.write_bytes(b"previous pass")
    neighbour = folder / "keep_me.txt"
    neighbour.write_text("untouched", encoding="utf-8")
    reused_ok, reused_message = export_module.export_fbx(scene, reused_path)
    check(
        "Export FBX replaces an existing file and leaves its folder untouched",
        reused_ok
        and reused_path.read_bytes().startswith(b"Kaydara FBX Binary")
        and neighbour.read_text(encoding="utf-8") == "untouched"
        and not list(folder.glob(".reused_refined.*.fbx")),
        reused_message,
    )
    missing_ok, missing_message = export_module.export_fbx(
        scene, folder / "no_such_folder" / "out.fbx"
    )
    check(
        "Export FBX names a missing output folder instead of creating one",
        not missing_ok
        and "Output folder not found" in missing_message
        and not (folder / "no_such_folder").exists(),
        missing_message,
    )

    # A destination that cannot be written must refuse by name and leave no
    # partial file: a directory, a wrong suffix, or no path at all (S9).
    directory_destination = folder / "a_directory.fbx"
    directory_destination.mkdir()
    directory_ok, directory_message = export_module.export_fbx(
        scene, directory_destination
    )
    check(
        "Export FBX refuses a destination that is a directory, without a partial file",
        not directory_ok
        and directory_destination.is_dir()
        and not list(folder.glob(".a_directory.*.fbx")),
        directory_message,
    )
    suffix_ok, suffix_message = export_module.export_fbx(scene, folder / "out.txt")
    check(
        "Export FBX refuses a non-FBX suffix instead of writing it",
        not suffix_ok
        and not (folder / "out.txt").exists()
        and not (folder / "out.fbx").exists(),
        suffix_message,
    )
    empty_ok, empty_message = export_module.export_fbx(scene, "")
    check(
        "Export FBX refuses an empty destination by name",
        not empty_ok and "output path" in empty_message.lower(),
        empty_message,
    )

    # ---------------------------------------------------------------- #
    # S8: a fractional frame rate must survive the round trip
    # ---------------------------------------------------------------- #
    # Blender converts FBX times to frames with the *integer* ``render.fps``,
    # so a fractional rate lands every key on a subframe (27.5 fps puts frame 2
    # at 2.036364). Rounding those positions samples a linearly interpolated
    # pose instead of the authored one, and reporting the scene's rate reports
    # 24.0 for a 23.976 capture. Both are silent: the frames still look right.
    fractional_offsets = (
        {"Main": Vector3(x=3.0, y=2.0, z=1.0), "L_Ankle": Vector3(z=-4.0)},
        {"Main": Vector3(x=6.0, y=4.0, z=2.0), "L_Ankle": Vector3(z=-8.0)},
        {"Main": Vector3(x=9.0, y=6.0, z=3.0), "L_Ankle": Vector3(z=-12.0)},
    )
    for rate in (27.5, 23.976):
        rate_capture = folder / f"rate_{rate}.fbx"
        authored = write_capture(
            rate_capture,
            frames=(2, 9, 23),
            angles=(10.0, 45.0, 120.0),
            offsets=fractional_offsets,
            fps=rate,
        )
        reimported, rate_detail = app_bridge_state(
            rate_capture, folder / f"rate_{rate}_payload.json"
        )
        check(
            f"a {rate} fps capture keeps its exact sparse keyframes",
            reimported is not None and reimported.frames() == authored.frames(),
            rate_detail
            if reimported is None
            else f"{reimported.frames()} != {authored.frames()}",
        )
        check(
            f"a {rate} fps capture reports its own frame rate",
            # The bridge rounds its report to six decimals on top of a float32
            # ``fps_base`` quotient (measured ~4e-7 relative), so the 6-decimal
            # grid plus that noise is the real budget: 1e-6 sits on the knife
            # edge and can fail on rounding alone.
            reimported is not None and abs(reimported.fps - rate) <= 1e-5,
            rate_detail if reimported is None else f"{reimported.fps} != {rate}",
        )
        if reimported is not None:
            translation_drift, rotation_drift = domain_drift(authored, reimported)
            check(
                f"a {rate} fps capture keeps its domain poses at the authored frames",
                translation_drift <= 1e-3 and rotation_drift <= 5e-4,
                f"translation={translation_drift} cm, quaternion={rotation_drift}",
            )
    package_script = REPO / "blender_addon" / "package_extension.py"
    package_spec = importlib.util.spec_from_file_location(
        "aimation_package_extension", package_script
    )
    check(
        "the staged extension loads the bundled writer outside the repository",
        package_spec is not None and package_spec.loader is not None,
        str(package_script),
    )
    if package_spec is not None and package_spec.loader is not None:
        package_extension = importlib.util.module_from_spec(package_spec)
        package_spec.loader.exec_module(package_extension)
        package_root = folder / "staged_package"
        staged_extension = package_root / "aimation_transpose"
        package_extension.stage_extension(REPO, staged_extension)
        writer_probe = folder / "staged_writer_probe.py"
        writer_probe.write_text(
            """import importlib, sys
from pathlib import Path
package_root = Path(sys.argv[sys.argv.index("--") + 1])
sys.path.insert(0, str(package_root))
addon = importlib.import_module("aimation_transpose")
shared = addon.export._application_root().resolve()
expected = (package_root / "aimation_transpose" / "_shared").resolve()
adapter = addon.export._application_adapter()
if shared != expected or not Path(adapter.__file__).resolve().is_relative_to(expected):
    raise AssertionError(f"writer loaded from {adapter.__file__}, expected {expected}")
print("STAGED_SHARED_WRITER_OK")
""",
            encoding="utf-8",
        )
        staged_probe = subprocess.run(
            [
                bpy.app.binary_path,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                str(writer_probe),
                "--",
                str(package_root),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            cwd=str(folder),
        )
        check(
            "the packaged extension imports the byte-identical app writer",
            staged_probe.returncode == 0
            and "STAGED_SHARED_WRITER_OK" in staged_probe.stdout,
            staged_probe.stderr[-1200:],
        )
    check(
        "the returned animation is drawn in the animator's own viewport",
        source.name in scene.objects,
    )
    preview.hide_capture(scene)
    check(
        "the returned skeleton leaves the viewport again on the next session",
        source.name not in scene.objects,
    )

    # S9: the same promise the forward bake makes, for a failure inside the
    # write loop — action, pose, and the half-built action.
    original_channels = transpose.key_channels
    channel_calls: list[int] = []

    def failing_channels(target, mode, frame):
        channel_calls.append(1)
        if len(channel_calls) == 2:
            raise RuntimeError("smoke-injected failure")
        return original_channels(target, mode, frame)

    returned_before = source.animation_data.action
    capture_basis = {bone.name: bone.matrix_basis.copy() for bone in source.pose.bones}
    actions_before_return = {action.name for action in bpy.data.actions}
    transpose.key_channels = failing_channels
    try:
        ok, message = returnbake.bake(scene)
    finally:
        transpose.key_channels = original_channels
    return_left_over = {
        action.name for action in bpy.data.actions
    } - actions_before_return
    check(
        "a failed return bake reports a named reason",
        not ok and message.startswith("Return bake failed:"),
        message,
    )
    check(
        "a failed return bake leaves no half-built action",
        not return_left_over,
        str(return_left_over),
    )
    check(
        "a failed return bake puts the capture's previous action back",
        source.animation_data.action is returned_before,
    )
    check(
        "a failed return bake restores every pose bone",
        all(
            same_basis(bone.matrix_basis, capture_basis[bone.name])
            for bone in source.pose.bones
        ),
    )
    check("the return bake operator is registered", registered("return_bake"))

    # -- the viewport surface the tool does write --------------------------- #
    # The tool owns no window (L34), and the crash that killed the first user
    # test was an assignment to `Window.width` — read-only, and only reachable
    # on a real screen. So the guard is a ban: the add-on never assigns a
    # `Window` property at all, only reads `scene`/`view_layer` and asks the
    # areas to repaint. Types are looked up by RNA id, never by class name: 5.2
    # calls these `View3DShading` / `View3DOverlay`, and an earlier draft of this
    # very check crashed on the wrong name.
    def readonly_of(rna_id: str, prop: str):
        for class_name in dir(bpy.types):
            candidate = getattr(bpy.types, class_name, None)
            rna = getattr(candidate, "bl_rna", None)
            if rna is not None and rna.identifier == rna_id:
                return rna.properties[prop].is_readonly
        return "MISSING"

    window_ro = {
        name: readonly_of("Window", name)
        for name in ("scene", "view_layer", "width", "height", "x", "y")
    }
    check(
        "a window's scene and view layer are there to read",
        window_ro["scene"] is False and window_ro["view_layer"] is False,
        str(window_ro),
    )
    check(
        "a window cannot be sized, which is why nothing tries",
        all(window_ro[name] is True for name in ("width", "height", "x", "y")),
        str(window_ro),
    )

    package = Path(__file__).resolve().parent.parent / "aimation_transpose"
    window_writes = {
        path.name: sorted(set(re.findall(r"\bwindow\.(\w+)\s*=(?!=)", text)))
        for path in sorted(package.glob("*.py"))
        for text in (path.read_text(encoding="utf-8"),)
        if re.search(r"\bwindow\.(\w+)\s*=(?!=)", text)
    }
    check(
        "no module writes a Window property",
        not window_writes,
        str(window_writes),
    )

    probe_area = next(
        (area for area in bpy.data.screens[0].areas if area.type == "VIEW_3D"), None
    )
    check(
        "the tool can ask a viewport to repaint",
        probe_area is not None and callable(getattr(probe_area, "tag_redraw", None)),
    )
    try:
        preview.tag_redraw()
    except Exception as error:  # noqa: BLE001 - the repaint must never raise
        check("repainting every 3D view never raises", False, repr(error))
    else:
        check("repainting every 3D view never raises", True)
    # The hover overlay decides where to paint by comparing the region Blender
    # hands the draw handler against the one the modal measured, so a region has
    # to be identifiable as a plain number (measured on 5.2.3).
    probe_region = next(
        (
            region
            for area in bpy.data.screens[0].areas
            for region in area.regions
            if region.type == "WINDOW"
        ),
        None,
    )
    check(
        "a region is identifiable by pointer for the hover overlay",
        probe_region is not None and isinstance(probe_region.as_pointer(), int),
        str(probe_region),
    )

    # -- S8: a fractional capture lands on its authored frames -------------- #
    # Blender converts FBX times with the *integer* `render.fps`, so a 27.5 fps
    # capture puts authored frame 2 on 2.036364. The action is stepped, so
    # sampling frame 2 would read the *previous* key's pose — a whole key of
    # error. The import has to divide that scale back out.
    for fractional_rate in (27.5, 23.976):
        fractional_name = f"rate_take_{fractional_rate}.fbx"
        authored_fractional = write_capture(
            folder / fractional_name,
            frames=(2, 9, 23),
            angles=(10.0, 45.0, 120.0),
            fps=fractional_rate,
        )
        props.refresh_captures(scene, bpy.context)
        fractional_names = [item.name for item in scene.capture_items]
        check(
            f"a {fractional_rate} fps capture joins the list",
            fractional_name in fractional_names,
            str(fractional_names),
        )
        if fractional_name not in fractional_names:
            continue

        scene.capture_index = fractional_names.index(fractional_name)
        preview._deferred_load()
        fractional = preview.source_armature()
        fractional_action = (
            None if fractional is None else fractional.animation_data.action
        )
        check(
            f"a {fractional_rate} fps capture is imported on its authored frames",
            fractional_action is not None
            and key_positions(fractional_action) == [2.0, 9.0, 23.0],
            str(
                None
                if fractional_action is None
                else key_positions(fractional_action)
            ),
        )
        capture_rate = (
            None
            if capture_scene is None
            else capture_scene.render.fps / (capture_scene.render.fps_base or 1.0)
        )
        check(
            f"the {fractional_rate} fps capture scene plays at its authored rate",
            capture_rate is not None
            and abs(capture_rate - fractional_rate) <= 1e-5,
            str(capture_rate),
        )
        if fractional_action is not None:
            spin = channel_values(
                fractional_action, 'pose.bones["Pelvis"].rotation_quaternion'
            )
            measured = (
                tuple(round(spin[0].evaluate(frame), 5) for frame in (2, 9, 23))
                if spin
                else ()
            )
            expected = tuple(
                round(math.cos(math.radians(angle) / 2.0), 5)
                for angle in (10.0, 45.0, 120.0)
            )
            check(
                f"a {fractional_rate} fps capture uses its authored poses",
                measured == expected,
                f"{measured} != {expected}",
            )

        # Check both fractional paths end to end through the return bake, shared
        # writer, and application bridge; 23.976 specifically exercises the
        # custom-TimeMode case end to end.
        scene.target_rig = mirror
        scene.mapping_items.clear()
        mapping.link(scene, "Main", "BONE", mirror.name, "Main")
        mapping.link(scene, "Pelvis", "BONE", mirror.name, "Pelvis")
        mapping.link(scene, "L_Ankle", "BONE", mirror.name, "L_Ankle")
        forward_ok, forward_message = transpose.bake(scene)
        check(
            f"a {fractional_rate} fps capture bakes at its authored frames",
            forward_ok and transpose.keyed_frames(mirror) == (2, 9, 23),
            f"{forward_message} "
            + str(None if not forward_ok else transpose.keyed_frames(mirror)),
        )
        returned_ok, returned_message = returnbake.bake(scene)
        check(
            f"a {fractional_rate} fps capture returns to the production skeleton",
            returned_ok,
            returned_message,
        )
        fractional_export = folder / f"rate_take_{fractional_rate}_refined.fbx"
        exported_ok, exported_message = export_module.export_fbx(
            scene, fractional_export
        )
        check(
            f"Export FBX writes a {fractional_rate} fps capture",
            exported_ok and fractional_export.is_file(),
            exported_message,
        )
        exported_state, exported_detail = (
            app_bridge_state(
                fractional_export,
                folder / f"rate_take_{fractional_rate}_refined_payload.json",
            )
            if exported_ok
            else (None, "")
        )
        check(
            f"a {fractional_rate} fps export re-imports at its authored frames",
            exported_state is not None and exported_state.frames() == (2, 9, 23),
            exported_detail
            if exported_state is None
            else str(exported_state.frames()),
        )
        check(
            f"a {fractional_rate} fps export keeps its frame rate",
            exported_state is not None
            and abs(exported_state.fps - fractional_rate) <= 1e-5,
            "" if exported_state is None else str(exported_state.fps),
        )
        if exported_state is not None:
            export_translation, export_rotation = domain_drift(
                authored_fractional, exported_state
            )
            check(
                f"a {fractional_rate} fps export keeps its domain poses",
                export_translation <= 1e-3 and export_rotation <= 5e-4,
                f"translation={export_translation} cm, quaternion={export_rotation}",
            )

    addon.unregister()


try:
    main()
except Exception:  # noqa: BLE001 - a smoke script must print why it died
    traceback.print_exc()
    _FAILURES.append("unhandled exception")

print(f"\nSMOKE {'FAILED' if _FAILURES else 'PASSED'} ({len(_FAILURES)} failure(s))")
for failure in _FAILURES:
    print(f"  - {failure}")
if _FAILURES:
    raise SystemExit(1)
