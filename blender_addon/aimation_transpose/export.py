"""Export the returned capture as the application's sparse, stepped FBX (S8)."""

import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import bpy
import mathutils
from bpy_extras.io_utils import ExportHelper

from . import captures, prefs, preview, props, returnbake, transpose

__all__ = ["AIMATION_OT_export_fbx", "build_state", "export_fbx", "problem"]

_BRIDGE_TIMEOUT_SECONDS = 300
_APPLICATION_ADAPTER = None


class ExportError(RuntimeError):
    """The returned animation could not be represented or written safely."""


def _application_root() -> Path:
    """Find the bundled application package, or the source checkout in development."""
    addon_root = Path(__file__).resolve().parent
    bundled = addon_root / "_shared"
    if (bundled / "aimation_actor").is_dir():
        return bundled
    for candidate in (addon_root, *addon_root.parents):
        if (candidate / "aimation_actor" / "adapters" / "io" / "fbx_adapter.py").is_file():
            return candidate
    raise ExportError(
        "The shared application FBX writer is not bundled; stage the extension "
        "with blender_addon/package_extension.py"
    )


def _application_adapter():
    """Load the same adapter/writer implementation the desktop app uses."""
    global _APPLICATION_ADAPTER
    if _APPLICATION_ADAPTER is not None:
        return _APPLICATION_ADAPTER
    root = str(_application_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        _APPLICATION_ADAPTER = importlib.import_module(
            "aimation_actor.adapters.io.fbx_adapter"
        )
    except Exception as error:  # noqa: BLE001 - report the package failure to the panel
        raise ExportError(f"The shared application FBX writer could not load: {error}") from error
    return _APPLICATION_ADAPTER


def _capture_path(owner, context=None) -> Path | None:
    if owner is None or not owner.capture_loaded:
        return None
    preferences = prefs.preferences(context or bpy.context)
    directory = (
        ""
        if preferences is None
        else bpy.path.abspath(preferences.capture_folder)
    )
    path = captures.resolve_capture(
        directory,
        owner.capture_loaded,
        props.explicit_path(owner, owner.capture_loaded),
    )
    return path if path is not None and path.is_file() else None


def problem(owner, context=None) -> str:
    """Why the returned animation cannot be exported yet, or ``""`` when ready."""
    if owner is None:
        return "No scene is available in this context"
    if owner.mapping_active:
        return "Finish the mapping session before exporting"
    source = preview.source_armature()
    if source is None:
        return "No capture is loaded"
    action = source.animation_data.action if source.animation_data else None
    if action is None or not action.get(returnbake.RETURNED_ACTION_MARKER, False):
        return "Run Return before exporting the refined animation"
    if not transpose.keyed_frames(source):
        return "The returned animation has no keyframes to export"
    if _capture_path(owner, context) is None:
        return f"Original capture not found: {owner.capture_loaded}"
    if not Path(bpy.app.binary_path).is_file():
        return "Blender's executable is unavailable for bridge-convention conversion"
    try:
        _application_adapter()
    except ExportError as error:
        return str(error)
    return ""


def _read_bridge_payload(path: Path) -> dict:
    """Read the original file using the application's default FBX bridge convention."""
    api_root = _application_root()
    bridge = api_root / "aimation_actor" / "adapters" / "io" / "fbx" / "blender_import.py"
    if not bridge.is_file():
        raise ExportError(f"The application's FBX bridge is missing: {bridge.name}")
    with tempfile.TemporaryDirectory(prefix="aimation-export-") as directory:
        payload_path = Path(directory) / "bridge.json"
        command = [
            bpy.app.binary_path,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(bridge),
            "--",
            str(path),
            str(payload_path),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_BRIDGE_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ExportError("The bridge-convention import timed out") from error
        except OSError as error:
            raise ExportError(f"The bridge-convention import could not start: {error}") from error
        if result.returncode != 0:
            detail = result.stderr.strip().splitlines()
            suffix = f": {detail[-1]}" if detail else ""
            raise ExportError(f"The bridge-convention import failed{suffix}")
        if not payload_path.is_file():
            raise ExportError("The bridge-convention import produced no payload")
        try:
            return json.loads(payload_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ExportError(f"The bridge-convention payload is invalid: {error}") from error


def _rest_matrices(payload: dict) -> dict:
    """Rebuild armature-space rest matrices from the bridge's parent-local values."""
    bones = {bone["name"]: bone for bone in payload["bones"]}
    pending = list(payload["bones"])
    matrices = {}
    while pending:
        ready = [
            bone
            for bone in pending
            if bone["parent"] is None or bone["parent"] in matrices
        ]
        if not ready:
            raise ExportError("The bridge skeleton has a missing or cyclic parent")
        for bone in ready:
            rotation = mathutils.Quaternion(bone["rest_q"])
            local = rotation.to_matrix().to_4x4()
            local.translation = mathutils.Vector(bone["rest_t"])
            parent = bone["parent"]
            matrices[bone["name"]] = (
                local if parent is None else matrices[parent] @ local
            )
        ready_names = {bone["name"] for bone in ready}
        pending = [bone for bone in pending if bone["name"] not in ready_names]
    if "Main" not in bones or bones["Main"]["parent"] is not None:
        raise ExportError("The bridge skeleton does not have Main as its root")
    return matrices


def _same_quaternion(left, right, tolerance=1e-4) -> bool:
    direct = max(abs(a - b) for a, b in zip(left, right, strict=True))
    flipped = max(abs(a + b) for a, b in zip(left, right, strict=True))
    return min(direct, flipped) <= tolerance


def _check_import_conventions(source, bridge: dict) -> None:
    source_bones = {
        bone.name: None if bone.parent is None else bone.parent.name
        for bone in source.data.bones
    }
    bridge_bones = {bone["name"]: bone["parent"] for bone in bridge["bones"]}
    if source_bones != bridge_bones:
        raise ExportError("The add-on and bridge imports produced different skeletons")
    source_world = source.matrix_world
    if not _same_quaternion(
        tuple(source_world.to_quaternion()),
        tuple(bridge["world_quaternion"]),
    ):
        raise ExportError("The add-on and bridge imports disagree on armature rotation")
    scale = tuple(source_world.to_scale())
    if max(scale) - min(scale) > 1e-5 or abs(scale[0] - bridge["world_scale"]) > 1e-5:
        raise ExportError("The application writer requires a uniform armature scale")


def build_state(owner):
    """Convert the returned action to the app bridge's basis and domain timeline."""
    reason = problem(owner)
    if reason:
        raise ExportError(reason)
    source = preview.source_armature()
    source_path = _capture_path(owner)
    if source is None or source_path is None:
        raise ExportError("The source capture or its original FBX is unavailable")

    api = _application_adapter()
    bridge = _read_bridge_payload(source_path)
    _check_import_conventions(source, bridge)
    rest = _rest_matrices(bridge)
    frames = transpose.keyed_frames(source)
    bones = {bone.name: bone for bone in source.data.bones}
    if set(bones) != set(rest):
        raise ExportError("The bridge rest matrices do not match the capture skeleton")

    source_scene = preview.capture_scene()
    old_frame = source_scene.frame_current
    old_pose_position = source.data.pose_position
    was_linked = source.name in owner.objects
    if was_linked:
        # The same armature must not be evaluated in two scene depsgraphs while
        # its return action is sampled (the return bake uses this same guard).
        preview.hide_capture(owner)
    payload = {
        "fps": float(owner.capture_fps or bridge["fps"]),
        "frame_start": frames[0],
        "frame_end": frames[-1],
        "world_quaternion": bridge["world_quaternion"],
        "world_scale": bridge["world_scale"],
        "bones": bridge["bones"],
        "keyframes": [],
    }
    try:
        source.data.pose_position = "POSE"
        # Prime the hidden scene's depsgraph; its first non-active read can lag.
        source_scene.frame_set(frames[0])
        source_scene.view_layers[0].update()
        for frame in frames:
            source_scene.frame_set(frame)
            source_scene.view_layers[0].update()
            source_pose = {
                pose_bone.name: pose_bone.matrix.copy()
                for pose_bone in source.pose.bones
            }
            bridge_pose = {
                name: source_pose[name] @ bones[name].matrix_local.inverted() @ rest[name]
                for name in bones
            }
            local_poses = {}
            for bone in bridge["bones"]:
                name = bone["name"]
                parent = bone["parent"]
                local = (
                    bridge_pose[name]
                    if parent is None
                    else bridge_pose[parent].inverted() @ bridge_pose[name]
                )
                quaternion = local.to_quaternion()
                local_poses[name] = {
                    "t": list(local.to_translation()),
                    "q": [
                        quaternion.w,
                        quaternion.x,
                        quaternion.y,
                        quaternion.z,
                    ],
                }
            payload["keyframes"].append({"frame": frame, "bones": local_poses})
    finally:
        source.data.pose_position = old_pose_position
        # Assigned, never frame_set: restoring the hidden playhead must not run
        # handlers after sampling.
        source_scene.frame_current = old_frame
        if was_linked:
            preview.show_result(owner)
            source.data.pose_position = old_pose_position
    return api.state_from_payload(payload)


def _write_atomically(state, path: Path) -> None:
    adapter = _application_adapter().BlenderFbxAdapter()
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.",
        suffix=".fbx",
        dir=str(path.parent),
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        adapter.save(state, temporary_path)
        os.replace(temporary_path, path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def export_fbx(owner, filepath: str | Path) -> tuple[bool, str]:
    """Write the returned timeline through the shared application writer."""
    reason = problem(owner)
    if reason:
        return False, reason
    path = Path(bpy.path.abspath(str(filepath)))
    if not path.name:
        return False, "Choose an FBX output path"
    if path.suffix.lower() != ".fbx":
        if path.suffix:
            return False, "The output path must use the .fbx extension"
        path = path.with_suffix(".fbx")
    if not path.parent.is_dir():
        return False, f"Output folder not found: {path.parent}"
    try:
        state = build_state(owner)
        _write_atomically(state, path)
    except Exception as error:  # noqa: BLE001 - operator must report every failure (S9)
        return False, f"FBX export failed: {error}"
    return True, f"Exported {len(state.keyframes)} sparse frame(s) to {path.name}"


class AIMATION_OT_export_fbx(bpy.types.Operator, ExportHelper):
    """Export the returned capture animation as an application-compatible FBX."""

    bl_idname = "aimation.export_fbx"
    bl_label = "Export FBX"
    bl_description = (
        "Write the returned animation as a sparse FBX using the application's writer"
    )
    bl_options = {"REGISTER"}

    filename_ext = ".fbx"
    filter_glob: bpy.props.StringProperty(  # type: ignore[valid-type]
        default="*.fbx",
        options={"HIDDEN"},
        maxlen=255,
    )
    check_existing: bpy.props.BoolProperty(  # type: ignore[valid-type]
        default=True,
        options={"HIDDEN"},
    )

    def invoke(self, context, event):
        owner = props.tool_scene(context)
        reason = problem(owner, context)
        if reason:
            if owner is not None:
                props.report(owner, reason)
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        original = _capture_path(owner, context)
        self.filepath = str(
            original.with_name(f"{original.stem}_refined.fbx")
        )
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        owner = props.tool_scene(context)
        ok, message = export_fbx(owner, self.filepath)
        if owner is not None:
            props.report(owner, message)
        self.report({"INFO"} if ok else {"WARNING"}, message)
        return {"FINISHED"} if ok else {"CANCELLED"}


def register() -> None:
    bpy.utils.register_class(AIMATION_OT_export_fbx)


def unregister() -> None:
    bpy.utils.unregister_class(AIMATION_OT_export_fbx)
