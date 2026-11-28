"""The transposition panel (S1, S2, S9).

The panel lives in a 3D viewport sidebar and is deliberately reachable from
**either** window: the animator's own, and the viewer window the tool opens. The
viewer window's context scene is the preview scene, which holds none of the tool's
state, so every control is drawn against the owner scene (`props.tool_scene`) —
otherwise the tool looks like it vanished the moment the viewer opened.
"""

from __future__ import annotations

import bpy

from . import mapping, prefs, preview, props, retarget, transpose

__all__ = ["AIMATION_PT_transpose", "AIMATION_UL_captures", "AIMATION_UL_links"]


def _link_columns(layout):
    """The same target/source/mode split for headers and UIList rows.

    Sized for the sidebar's default 280 px, which is what the animator sees
    without dragging it. A long control or bone name truncates with an ellipsis;
    the cell itself opens the selector, where every name is readable in full, and
    widening the sidebar shows more.
    Never widen the panel itself: ``ui_units_x`` does not enlarge a panel, it
    forces the size of *every item* in the layout and shreds the sidebar (L33).
    """
    split = layout.split(factor=0.37, align=True)
    target = split.column(align=True)
    remainder = split.column(align=True)
    split = remainder.split(factor=0.59, align=True)
    source = split.column(align=True)
    mode = split.column(align=True)
    return target, source, mode


class AIMATION_UL_captures(bpy.types.UIList):
    """One row per capture FBX found in the capture folder (S2)."""

    bl_idname = "AIMATION_UL_captures"

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag
    ):
        loaded = item.name == getattr(data, "capture_loaded", "")
        layout.label(text=item.name, icon="CHECKMARK" if loaded else "DOT")


class AIMATION_UL_links(bpy.types.UIList):
    """Editable target/source columns followed by the per-link mode (S7)."""

    bl_idname = "AIMATION_UL_links"

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag
    ):
        target_column, source_column, mode_column = _link_columns(layout)
        target_label = _target_label(data, item)
        target_column.operator_context = "INVOKE_REGION_WIN"
        # No icon: at the sidebar's default width every pixel inside a column is
        # text room, and the label already says "Choose control" or "(empty)".
        target = target_column.operator("aimation.edit_mapping", text=target_label)
        target.index = index
        target.field = "TARGET"
        source_column.operator_context = "INVOKE_REGION_WIN"
        source = source_column.operator(
            "aimation.edit_mapping",
            text=_source_label(item),
        )
        source.index = index
        source.field = "SOURCE"
        # A plain button, not an enum dropdown: the dropdown's arrow costs about
        # 20 px the sidebar's default width does not have to spare (L33).
        mode_column.operator_context = "INVOKE_REGION_WIN"
        mode = mode_column.operator(
            "aimation.edit_mapping",
            text=_mode_label(item),
        )
        mode.index = index
        mode.field = "MODE"


def _target_label(scene, item) -> str:
    """The target column's readable value, including missing or empty targets."""
    if item.kind == "EMPTY":
        if not item.object:
            return "Choose control"
        label = f"{item.object} (empty)"
        return label if mapping.resolves(item) else f"{label} (missing)"
    if not item.target_bone:
        return "Choose control"
    label = (
        item.target_bone
        if scene.target_rig is not None and item.object == scene.target_rig.name
        else f"{item.object}: {item.target_bone}"
    )
    return label if mapping.resolves(item) else f"{label} (missing)"


def _source_label(item) -> str:
    """Show when a stored source bone no longer exists in the loaded capture."""
    source = preview.source_armature()
    if not item.name:
        return "Choose capture bone"
    if source is not None and item.name not in source.data.bones:
        return f"{item.name} (missing)"
    return item.name


def _mode_label(item) -> str:
    """The mode's display text, so the cell reads as a word and not an identifier."""
    for identifier, label, _description in retarget.MODES:
        if identifier == item.mode:
            return label
    return item.mode


class AIMATION_PT_transpose(bpy.types.Panel):
    bl_idname = "AIMATION_PT_transpose"
    bl_label = "Transpose"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AImation"

    @classmethod
    def poll(cls, context):
        # Reachable in the viewer window too: there the state lives on the
        # preview scene's owner, not on the context scene.
        return props.tool_scene(context) is not None

    def draw(self, context):
        layout = self.layout
        scene = props.tool_scene(context)
        if scene is None:  # poll guarantees this, but a stale redraw can beat it
            return
        preferences = prefs.preferences(context)

        if preferences is None:
            layout.label(text="Add-on preferences are unavailable", icon="ERROR")
        else:
            column = layout.column(align=True)
            column.label(text="Capture folder", icon="FILE_FOLDER")
            row = column.row(align=True)
            row.prop(preferences, "capture_folder", text="")
            row.operator("aimation.refresh_captures", text="", icon="FILE_REFRESH")
        layout.operator("aimation.import_capture", icon="IMPORT")

        box = layout.box()
        box.label(text="Captures", icon="PRESET")
        row = box.row()
        row.template_list(
            "AIMATION_UL_captures",
            "",
            scene,
            "capture_items",
            scene,
            "capture_index",
            rows=6,
        )
        # A list the animator cannot prune is a list they stop trusting (S2).
        row.column(align=True).operator("aimation.remove_capture", text="", icon="X")

        viewer = layout.box()
        open_already = preview.viewer_window() is not None
        viewer.label(
            text="3D viewer: open" if open_already else "3D viewer: closed",
            icon="VIEW3D",
        )
        # Playback and scrubbing live on the viewer window's own timeline: the
        # panel deliberately carries no play button and no second frame slider,
        # both would only duplicate what that timeline already does.
        viewer.operator("aimation.open_viewer", text="Open" if open_already else "Open viewer")

        preview_scene = bpy.data.scenes.get(props.PREVIEW_SCENE)
        if preview_scene is None or scene.capture_last <= scene.capture_first:
            viewer.label(text="No capture loaded", icon="INFO")
        else:
            # Bind pose is what mapping shows; while a mapping session owns the
            # pose the toggle would let the animator break the very state the
            # clicks are measured against.
            bind_pose = viewer.row()
            bind_pose.enabled = not scene.mapping_active
            bind_pose.prop(scene, "preview_rest", text="Bind pose", toggle=True)
            if scene.preview_rest:
                # REST does not evaluate animation: without this the frozen
                # skeleton reads as a broken import rather than a chosen mode.
                viewer.label(text="Bind pose freezes the animation", icon="INFO")
                viewer.label(text="Untick it to watch it play.")

        mapping_box = layout.box()
        mapping_box.label(text="Mapping", icon="BONE_DATA")
        rig_field = mapping_box.row()
        # Locked while a session runs: the viewer is showing THIS rig in bind
        # pose, and switching it mid-session would leave the two out of step.
        rig_field.enabled = not scene.mapping_active
        rig_field.prop(scene, "target_rig", text="Rig")
        rig = scene.target_rig
        if rig is None:
            mapping_box.label(text="Pick the rig the animation drives", icon="INFO")
        elif rig.type != "ARMATURE":
            mapping_box.label(text=f"{rig.name} is not an armature", icon="ERROR")

        # The table's target selector must explain an empty choice set (S9).
        blockage = mapping.problem(scene)
        if blockage:
            mapping_box.label(text=blockage, icon="ERROR")
        else:
            controls = mapping.available(scene)
            mapping_box.label(
                text=f"{controls} targets available",
                icon="CHECKMARK",
            )

        linked = len(scene.mapping_items)
        mapping_box.label(
            text=f"{linked} mapping row(s)",
            icon="CHECKMARK" if linked else "DOT",
        )
        missing = mapping.unresolved(scene)
        if missing:
            mapping_box.label(
                text=f"{missing} row(s) incomplete",
                icon="ERROR",
            )

        if scene.mapping_active:
            if scene.mapping_pending:
                mapping_box.label(
                    text=f"{scene.mapping_pending}: Ctrl-click its rig control", icon="TIME"
                )
            else:
                mapping_box.label(text="Click a capture bone in the viewer", icon="INFO")
            if rig is not None:
                mapping_box.label(
                    text=f"{rig.name} is next to the capture, in bind pose",
                    icon="BONE_DATA",
                )
            mapping_box.label(text="Esc or right-click finishes", icon="INFO")
            mapping_box.operator("aimation.finish_mapping", text="Finish", icon="CHECKMARK")
        else:
            mapping_box.operator("aimation.map_bones", text="Map bones", icon="BONE_DATA")

        # A plain section, like "Capture folder": a box would spend ~12 px of the
        # sidebar's 280 on padding the names need, and every pixel inside a
        # column is text room (L33).
        bake_box = layout.column(align=True)
        bake_box.label(text="Transpose", icon="ARMATURE_DATA")
        header_target, header_source, header_mode = _link_columns(bake_box)
        header_target.label(text="Control")
        header_source.label(text="Bone")
        header_mode.label(text="Mode")
        links_row = bake_box.row()
        links_row.enabled = not scene.mapping_active
        links_row.template_list(
            "AIMATION_UL_links",
            "",
            scene,
            "mapping_items",
            scene,
            "mapping_index",
            rows=2,
            maxrows=6,
        )
        # Add and Remove sit under the list instead of in a side column: the
        # sidebar's 280 px belong to the three name/mode columns (L33).
        source = preview.source_armature()
        mapped_sources = {item.name for item in scene.mapping_items if item.name}
        actions = bake_box.row(align=True)
        actions.enabled = not scene.mapping_active
        add_column = actions.column(align=True)
        add_column.enabled = (
            source is not None
            and any(bone.name not in mapped_sources for bone in source.data.bones)
        )
        add_column.operator_context = "INVOKE_REGION_WIN"
        add = add_column.operator("aimation.edit_mapping", text="Add", icon="ADD")
        add.field = "ADD"
        add.index = -1
        remove_column = actions.column(align=True)
        remove_column.enabled = bool(linked) and 0 <= scene.mapping_index < linked
        remove_column.operator_context = "EXEC_REGION_WIN"
        remove = remove_column.operator(
            "aimation.remove_mapping", text="Remove", icon="X"
        )
        remove.index = scene.mapping_index
        # The bake's own refusal is drawn before the button: a click that
        # explains itself only afterwards reads as a broken tool (S9).
        refusal = transpose.problem(scene)
        if refusal:
            bake_box.label(text=refusal, icon="ERROR")
        # No icon on purpose: icon names resolve at draw time, so a wrong one
        # fails only in front of the animator.
        bake_box.operator("aimation.transpose", text="Transpose")

        message = props.status(scene)
        if message:
            layout.label(text=message, icon="INFO")


def register() -> None:
    bpy.utils.register_class(AIMATION_UL_captures)
    bpy.utils.register_class(AIMATION_UL_links)
    bpy.utils.register_class(AIMATION_PT_transpose)


def unregister() -> None:
    bpy.utils.unregister_class(AIMATION_PT_transpose)
    bpy.utils.unregister_class(AIMATION_UL_links)
    bpy.utils.unregister_class(AIMATION_UL_captures)
