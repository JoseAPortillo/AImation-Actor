# Blender Transposition Tool

Branch: feat/blender-transpose
Delivery: one PR per work unit (viewer -> mapping -> retarget -> return bake); test runner: `.venv/Scripts/python.exe -m pytest -q --basetemp="$env:TEMP/aim-tmp"`
Contract: production joint names (`core/production_skeleton.py`), FBX conventions (`AGENTS.md`), `anim_offset = 0.0` on every capture import.

## Specs

1. **S1 — Capture in its own scene, shown only while mapping.** The selected
   capture must never disturb the animator's scene between sessions, and it
   must be visible while they map it.
   User, verbatim (L34): *"vamos a hacer un cambio. La ventana que abre para
   isolar el esqueleto no esta teniendo uso, es algo que realmente no aporta a
   nivel de usuario, vamos eliminar esta, no es necesaria."*
   The original ask (L1) wanted the skeleton isolated in a 3D view of its own;
   L34 removes that view, so the isolation now lives in the *scene*, not in a
   window.
   Acceptance: the source armature lives in its own scene (`AImation Capture`)
   that is **never displayed** — it exists so the bake can `frame_set` the
   capture without moving the animator's playhead or re-evaluating their rig;
   the animator's scene contains no capture between sessions; a mapping
   session links the armature *in addition* into that scene in bind pose and
   `finish` unlinks it, handing the viewport back; the scene it was linked into
   is remembered **by name**, so an object the animator owns is never removed;
   the capture is imported through the legacy importer with
   `automatic_bone_orientation=True`, so the skeleton keeps the shape the
   animator exported instead of an inside-out bone basis.
   The tool opens **no window**: no `wm.window_new`, no viewer operator, no
   panel box that reports one, no session clock (`preview_frame`,
   `preview_rest`, `preview_owner`, `props.owner_of`, the `frame_change_pre`
   handler) — all removed by L34. Play/pause, the second frame slider and the
   maximize toggle had already gone in L14.
   Checks: headless smoke proving the armature lands in the capture scene and
   not in the animator's between sessions, that a session links and unlinks
   it, that the rig never leaves its own scene, that the bake samples in
   `POSE` even when a session left the capture in `REST`, and that a bone
   whose rest offset goes down from the hips ends with its tail below its
   head; plus `tests/test_blender_addon_window.py`, which bans any viewer name
   and any `Window` property assignment across the package without Blender.
  
2. **S2 — Capture folder, import button, and listbox.** The tool lists the
   captures the animator exported and applies the selected one.
   User, verbatim: *"Dentro de la ventana de la herramienta de transposición
   podremos seleccionar el fbx a exportar, debajo del botón import capture,
   tendremos un listbox con varios fbx que hayamos podido capturar. Se aplica
   sobre el rig el que tengamos seleccionado en el listbox."*
   Acceptance: a remembered capture folder feeds a `UIList` of its `*.fbx`
   files, case-insensitively sorted; the `Import Capture` button opens a file
   picker and adds ONLY the picked file to the list, remembering its exact
   path without adopting its folder — the capture folder field is the
   whole-folder workflow; a hand-imported row survives folder refreshes and
   selecting or importing a row loads that capture; a Remove button drops the
   selected row from the list — the loaded capture stays loaded, and a removed
   folder file comes back on refresh.
   Checks: pure listing/sorting tests; headless smoke of the list refresh and
   of hand-imported rows loading, surviving refresh, and failing by name when
   their file vanishes, and of removal keeping the selection and never
   scheduling a load.

3. **S3 — Reload without duplication.** Changing the listbox row updates the
   existing skeleton instead of stacking a second one.
   User, verbatim: *"se cargará el fbx y cuando cambiemos en el listbox el fbx
   se actualizara en el esqueleto si ya existe, sino, lo carga como nuevo."*
   Acceptance: when the incoming capture has the same bone set, its Action is
   swapped onto the existing source armature and the duplicate is deleted;
   otherwise the old source is replaced. Exactly one source armature exists at
   any time.
   Checks: headless smoke with two synthetic captures (same bones -> one
   armature, action swapped).

4. **S4 — A-pose, grey/green mapping surface.** The skeleton is shown in rest
   pose with unmapped bones grey; clicking a bone asks for its control;
   a completed link turns that bone green.
    User, verbatim: *"de forma visual, tendremos un esqueleto en a-pose dentro
   de la ventana de la tool, el usuario marcara las parte del esqueleto que
   quiere transponer, el esqueleto aparece gris si pulsa un bone de ese
   esqueleto te pedirá que selecciones el control que corresponda a ese hueso.
   ej: si pulso el hueso de la mano en el UI tendría que seleccionar el control
    de la mano en el rig. una vez seleccionado este hueso se tornará verde si la
    conexión se ha realizado."*
    User, verbatim (L32): *"para el retarget, cuando seleccionamos un hueso del
    esqueleto importando con la captura con el ratón, inmediatamente despues
    podremos seleccionar con ctrl+click un control al que hacer el retarget."*
   Interaction, chosen by the user (L16) and superseded for direct mapping by
   L32: **normal-click a capture bone, then Ctrl-click its rig control in the
   animator's own viewport.** A session links the capture into the animator's
   scene, so both skeletons are drawn there and both clicks reach the mapping
   modal. Searchable selectors remain for editing
   the names in the mapping table and adding a row; targets include the rig's
   **non-deform** bones plus every empty in the file.
    Acceptance: `pose_position = 'REST'` while mapping (the Bind pose toggle is
    disabled for the session); a normal click on a capture bone marks it pending,
    and Ctrl-clicking a visible non-deform rig control creates or replaces the
    link; per-bone custom colours (grey -> pending -> green) via
    `Bone.color.custom.normal` + `show_bone_colors`, on both the bone and the
    pose bone; removing its mapping row turns its source bone grey again; a link
    is stored by source bone name and repaints on whichever capture armature is
    loaded; `Esc` / right-click ends the session and gives the viewport back; the
    modal refuses, by name, to start anywhere but a 3D viewport of the session's
    own scene; a
    rig whose bones are all deform is refused by name instead of showing an empty
    popup (user decision, L26); capture and rig hover labels name only visible
    bones (user requests, L27-L30); a Ctrl-click that produces no link names
    *why* — no visible control (with how many are hidden), the pointer outside
    the 3D view, a deform bone under the pointer, or the nearest control and its
    distance in cm against the pick radius — because one sentence for every
    cause made the animator's own report undiagnosable (L35).
    Checks: headless smoke of the activation refusals, forced REST, colour
    transitions, direct source-click then Ctrl-click target mapping, mode
    presets, link persistence across a capture reload, unlink, and the modal's
    window refusal; hover visibility, naming, and ray selection; the direct
    gesture and overlay appearance are manual GUI checks.

7. **S7 — Rig-agnostic targets.** A link target may be a bone or a plain object,
    because poles are sometimes empties.
    User, verbatim (L32): *"en el listado del addon, debemos tener, columna con
    nombre del control del rig, seguido columna con nombre del bone del
    esqueleto importado, otra columna como esta ahora, con, translate, rotation
    o full.
    El usuario debe poder cambiar el nombre del control y el nombre del bone al
    que esta haciendo el retarget, haciendo click sobre el nombre debe aparecer
    un listado de los controles del rig o de los bones del esqueleto importado,
    según corresponda.
    En el listado del addon con esta información nombres de controles y nombres
    de huesos, debe poderse borrar lineas o añadirlas para darle al usuario mas
    control a la hora de hacer el retarget."*
    Acceptance: a mapping list shows target control, imported capture bone, then
    the existing `POSITION` / `ROTATION` / `FULL` mode; clicking either name
    opens a searchable selector of rig controls/empties or imported capture
    bones, respectively. Add opens a selector of unmapped capture bones and
    creates a row; Remove deletes the selected row; one source bone cannot be
    mapped twice. Targets may be non-deform rig bones or `EMPTY` objects; the
    stored reference records `kind` + object name + bone name. Incomplete or
    missing targets are visibly counted and never treated as links; the bake
    continues with other valid bone links, while its zero-valid-bone-link refusal
    remains.
    Checks: headless smoke of ordered row fields, selector snapshots, add/remove,
    uniqueness and missing-control validation; manual check of editable columns
    and the add/remove buttons in Blender.

5. **S5 — Transpose.** One button moves the capture's animation onto the mapped
   controls of the selected rig.
   User, verbatim: *"Finalmente tendremos un botón Transpose o similar que
   indique al usuario que con ese botón se pasa la animación del esqueleto a
   los controles del rig seleccionado."*
   Acceptance: each mapped pair is applied with the constant rest offset
   `O = R_source⁻¹ · R_target`; the bake writes keys only at the source's keyed
   frames (sparse, BEZIER); unmapped controls are untouched.
   Interface settled by measurement (L22): the bake replaces the rig's action
   with a new one named `<rig> Transposed`, keeps the previous action by
   `use_fake_user`, and keys only the channels the link's mode owns
   (`rotation_quaternion`/`rotation_euler` per `rotation_mode`, `location`);
   bone scale is never keyed. "Untouched" is enforced at the value level: every
   channel the bake does not own, on mapped and unmapped bones alike, is put
   back to its pre-bake basis, because replacing the action would otherwise
   freeze an unkeyed channel at whatever the last sampled frame left in it. Any
   failure rolls all of it back and reports a named reason.
   Checks: pure `retarget_math` tests (rest-offset round trip, sparse frame
   selection); headless smoke of the baked action's frames, channels and
   untouched bones.

6. **S6 — Per-link mode with IK detection.** A link transfers rotation,
   position, or both, because a control rig mixes FK and IK.
   User decision: *IK en extremidades, FK en el resto.*
   Acceptance: `ROTATION` (default), `POSITION`, `FULL`; a target bone carrying
   an `IK` constraint preselects `FULL`; root/COG mapping defaults to
   `POSITION` so captured root motion is not lost.
   Measured refinement: real rigs put the constraint on the *shin*, not on the
   `foot_ik` control the animator picks (user's `RocketGirl_V009.blend`:
   `MCH-shin_ik.L/R`, `MCH-forearm_ik.L/R`), so a control counts as IK when it
   either **carries** an `IK` constraint or is the `target`/`subtarget` of one.
   The mode is preset when a link is new or its target changed; re-picking the
   same control keeps the animator's own choice, and the panel's links list
   exposes the per-row mode, so the preset is a default and never a lock.
   Checks: pure mode-resolution tests; headless smoke with a stubbed IK
   constraint.

8. **S8 — The same table runs backwards.** The return bake writes the rig's
   edited animation back onto the production skeleton, so the application can
   import the refined sparse FBX.
    Acceptance: `S = convert⁻¹ · (T_pose · O⁻¹)` over the same links, with the
    inverse applied in rig space before converting back to capture space; the
    production skeleton keeps its names, hierarchy, and `Main` root; channels
    the links do not own remain from the capture's existing action instead of
    silently disappearing when the action is replaced. An `Export FBX` action
    writes the sparse, stepped result directly from Blender through the same
    pure-Python writer implementation the application uses, with transforms
    converted into the read bridge's convention and the source frame rate
    preserved.
    Checks: pure inverse and convention-conversion tests; headless smoke of
    return-bake channels/values and exported FBX re-imports at 23.976 and 27.5
    fps through the app bridge, checking exact keyed frames, hierarchy, and
    domain poses at the original frame times.

9. **S9 — Honest limits.** Anything the tool cannot do must be visible, not
   silent.
   Acceptance: an unmapped bone, a missing capture, a failed import, an empty
   frame range, or a bake over zero links reports a named reason in the panel
   and never leaves a half-built state. A Ctrl-click that links nothing is a
   named limit too: its four causes are reported separately, and when the cause
   is aim it names the nearest control, its distance, and the radius the pick
   used (L35).
   Checks: pure guard tests; headless smoke of the empty-folder path.

## Tasks

| ID | Spec | Route | Status | Commit |
| -- | ---- | ----- | ------ | ------ |
| T1 | S1, S2, S9 | inline | done | `f840ac3` (PR #9) — Add-on package: extension manifest, preferences, capture listing, preview scene, import/refresh into it, panel + UIList. RED/GREEN: pure `captures`/`clock` tests; `headless_smoke.py` checks the preview scene owns the only armature, the working scene owns none, and a missing folder/capture fails named. |
| T2 | S1, S9 | inline | done | `964f8ea` + `3973574` + `2a719b7` (PR #9) — Viewer controls moved into the tool panel, the viewer window's own timeline plays/scrubs the capture, `Import Capture` single-file, capture-list `Remove`. Also `dccef35` (viewer animates, panel reachable from it) and `da89a8b` (legacy importer + `automatic_bone_orientation`). The timer clock, play button, frame slider and maximize toggle were removed by user decision (L14). RED/GREEN: `clock.frame_at` tests (advance, truncate, wrap, non-zero range start, no rate, empty and single-frame ranges); smoke checks the frame range/rate binding, the working scene restored to 24 fps / 1-250 / frame 7 after an import, and that removing a row never schedules a load of the row the clamp lands on. The window itself is a manual check. |
| T3 | S4, S7 | inline | in progress | `a87a8a1` (PR #9), `00bea55`, `b044320`, `16a0333`, `94119fa` — Existing click-to-map surface, rig-in-viewer, picker and hover fixes; prior interactive popup/hover defects are now resolved (L26-L31). **Expanded by L32:** direct source-click then Ctrl-click target selection; editable target/source/mode columns; Add/Remove mapping rows. Route remains inline: one behavior sharing the existing mapping model, modal and UIList, with no Writer trigger. Built in `18fa2c8` (L32): smoke 165 -> 182 checks green, full pytest exit 0, `ruff check .` clean, installed-GUI probe green; assess `medium` / `under_budget`. **Rebuilt by L33:** the sidebar panel was broken by `ui_units_x`; the table is now sized for the real 280 px region, the mode is a click cell, the list grows with its rows, and `tests/test_blender_addon_layout.py` bans forced item widths — smoke 182 -> 185, pytest and ruff green; the animator confirmed the panel in the real sidebar (L33 g). Pending: the animator's interactive confirmation of the mapping gestures, the three table cells and `Add`/`Remove`. |
| T4 | S5, S6 | inline | done | `513ab00` — see L23. Transpose bake: `retarget.py` (pure: rest offset `O`, `T = S·O`, `S = T·O⁻¹`, per-link modes, `keyed_frames`), `tests/test_blender_addon_retarget.py` (21 cases green), `transpose.py` (`problem`, `keyed_frames`, `bake`, `AIMATION_OT_transpose`), `MappingItem.mode` + `scene.mapping_index`, `mapping.link` mode preset with `_carries_ik`, `resolves` made public, `AIMATION_UL_links` + the Transpose box. Route evidence: one understood unit, no Writer trigger reason; the math was settled by six throwaway bpy probes recorded in L22. RED/GREEN: smoke 103 -> 143 checks, mutation-tested (6 of 9 caught, the 3 that survived and why in L23), full pytest 526 green, `ruff check .` clean. Pending: the animator's interactive retest after the install sync. Follow-up `8e8e593` (L24): the independent verifier's blocker — a failed bake left the half-built action behind — plus axis-angle restore; smoke 143 -> 149 checks, retarget cases 21 -> 23. |
| T5 | S8 | inline | done | `351700a` (initial bake) + `b54ad80` (return-bake correction) + `265158b` (direct shared-writer export checkpoint) + `1b6e79d` (fractional-rate correction) + `61bbadd` (export dialog fix, L44) + doc commits `c948558`, `551c22b` - see L36-L41, L44-L46. The independent targeted recheck met B1-B4; Blender 5.2.3 smoke passes 258 checks, pytest 598 collected and green, and Ruff is clean. The installed extension matches all 27 staged files at `61bbadd` by SHA-256, with no `__pycache__`. The animator restarted Blender and confirmed the interactive `Export FBX` acceptance (L45): the file dialog opens and the exported refined FBX returns the golden poses stepped. Closed by the animator's instruction (L46); the native review of `5064d3a` (lineage `review-b02c6de869cdc9c6`) was never approved because the host review transport relay refused all reviewer launches (`relay_unavailable`, L43 d / L44 f), recorded as an honest limit. |
| T6 | S1 | inline | done | this work unit - **L34: the isolated viewer window removed.** `preview.py` keeps the capture scene and gains `show_capture`/`hide_capture`/`hold_target_rig`/`release_target_rig`/`tag_redraw`; `open_window`, `viewer_window`, `_shares_layout`, `_configure_viewports`, `frame_viewer`, `_frame_objects`, `_extent_points`, `AIMATION_OT_open_viewer` and the panel's viewer box are gone, as are `preview_frame`/`preview_rest`/`preview_owner`, their RNA callbacks, `props.owner_of` and the `frame_change_pre` handler; `PREVIEW_SCENE` -> `CAPTURE_SCENE`. `transpose.bake` lost its `_restore`/`rest_was` no-op (the capture is never in `REST` after `hide_capture`). Route inline: one understood change inside the existing mapping model, no Writer trigger. RED/GREEN: smoke 185 -> 184 checks; full pytest green; `ruff check .` clean. `14d7b11`; assess `medium` / `under_budget`. |
| T7 | S4, S9 | inline | done | this work unit - **L35: a Ctrl-click that links nothing says why.** `picking.nearest_segment` (pure, pytest-covered) answers "closest bone and how far"; `mapping._pick_threshold` became the one definition of the click radius, shared by the pick and by the message, so the number in the panel is the number the pick compared against; `_miss_reason` replaced the single sentence every failure printed with four separate causes, and the normal-click miss stopped telling the animator to Ctrl-click. Route inline: one behaviour on the existing modal, no Writer trigger. RED/GREEN: the new smoke block drives the real `_bone_under` -> `_pick` -> `picking` chain against an armature with a world transform (the old block stubbed `_bone_under`, so the geometry was never exercised); against the previous `mapping.py` both message checks fail with the exact text the animator reported. Smoke 184 -> 187 checks; full pytest green; `ruff check .` clean. `5fb1140`; assess `medium` / `under_budget` over the open slice from `f0c6768`, so no review was due and none was started. |

## Log

- **L1.** User, verbatim: *"vamos con la transposición.
  Dentro de la ventana de la herramienta de transposición podremos seleccionar
  el fbx a exportar, debajo del botón import capture, tendremos un listbox con
  varios fbx que hayamos podido capturar. Se aplica sobre el rig el que
  tengamos seleccionado en el listbox.
  de forma visual, tendremos un esqueleto en a-pose dentro de la ventana de la
  tool, el usuario marcara las parte del esqueleto que quiere transponer, el
  esqueleto aparece gris si pulsa un bone de ese esqueleto te pedirá que
  selecciones el control que corresponda a ese hueso. ej: si pulso el hueso de
  la mano en el UI tendría que seleccionar el control de la mano en el rig.
  una vez seleccionado este hueso se tornará verde si la conexión se ha
  realizado.
  Finalmente tendremos un botón Transpose o similar que indique al usuario que
  con ese botón se pasa la animación del esqueleto a los controles del rig
  seleccionado.
  Visualización del esqueleto importado del fbx, este lo veremos en el propio
  viewport de blender, se cargará el fbx y cuando cambiemos en el listbox el
  fbx se actualizara en el esqueleto si ya existe, sino, lo carga como nuevo."*
- **L2.** User correction/extension, verbatim: *"podemos tener un visor 3d en
  el UI de la tool para poder visualizar el esqueleto importado aislando este a
  esa ventana 3d con un botón play/pause un timeslider que el usuario pueda ver
  la animación y el esqueleto no moleste en el viewport. Añade esto al plan"*
  — accepted: the source lives in its own scene shown in a secondary window, so
  isolation is architectural, not a viewport toggle.
- **L3.** User decision, verbatim: *"IK en extremidades, FK en el resto"* —
  the link mode is resolved per bone, with `FULL` preselected when the target
  carries an IK constraint.
- **L4.** Platform findings (2026-10-30, Blender 5.2.3 LTS, verified by
  `--background` introspection): `Bone.color.is_custom` + `custom` exist
  (per-bone grey/green is real), `Armature.show_bone_colors` exists,
  `PoseBone.matrix` is writable, `nla.bake` exposes `visual_keying` /
  `bake_types`, `wm.window_new` exists, `Window.scene` and `Area.type` are
  writable, `app.timers.register` exists. A UI panel cannot host a 3D view, so
  the viewer is a secondary window — stated to the user before the plan closed.
- **L5.** Scope decisions: the add-on ships inside this repository (the joint
  names and FBX conventions are the contract and must not drift); the pure
  retarget math stays `bpy`-free so it runs under the repository's pytest, and
  the `bpy` shell is validated with a headless smoke script - the same policy
  as the FBX read bridge.
- **L6.** Import-context finding (2026-10-30, measured, Blender 5.2.3 LTS): the
  FBX importer must **not** run under `bpy.context.temp_override(scene=...)`.
  The override puts the objects in the right scene, but the importer builds the
  armature by entering edit mode through an operator, and that operator resolves
  the active object against the *real* context - the result is an armature with
  **zero bones** and a `KeyError: 'bpy_prop_collection[key]: key "Main" not
  found'` in `set_pose_matrix_and_custom_props`. Probe: plain import produced
  `bones=['Main','Pelvis','L_Ankle']`, the overridden import produced `bones=[]`
  while the objects did land in the overridden scene. Fix: import plainly into
  the working scene, then move the created objects into the preview scene, and
  restore the working scene's `render.fps`, `render.fps_base`, `frame_start`,
  `frame_end` and `frame_current` (assigned, never `frame_set`, so no handler
  runs). The importer rewrites `render.fps` from the file's `CustomFrameRate` -
  that rewritten value is exactly the capture's frame rate, and is read before
  the restore.
- **L7.** Verification evidence for T1/T2 (2026-10-30):
  `tests/test_blender_addon_captures.py` + `tests/test_blender_addon_clock.py`
  (22 tests) pass; `ruff check .` clean; `headless_smoke.py` passes 27 checks -
  preview scene owns exactly one armature, working scene owns none, the source
  is marked and in REST, range (0, 30) and 30 fps bound from a 30 fps capture,
  same-bone reload reuses the same object pointer and rebinds to (0, 20), a
  different bone set replaces it under the normalised name with the new bone
  present, a missing capture returns a named reason, a 0-byte capture fails the
  import and leaves the working scene untouched (the S9 cleanup), and a missing
  folder lists zero captures with the selection reset. The full pytest suite was
  green on a clean run; an unrelated `test_ai_hmr2_adapter` timeout test is flaky
  in this environment and fails on `main` too (verified in a worktree at
  `c55edad`). Not verified, by design: opening the secondary window
  (`--background` has no window manager).
- **L8.** Delivery (2026-10-30): T1+T2 committed as `f840ac3` on
  `feat/blender-transpose`, pushed, and opened as **PR #9** against `main`
  (1723 added lines). Delivery strategy `ask-on-risk` resolved by the user at
  **one PR with `size:exception`**: the viewer does not function split in half
  (without the import there is nothing for the panel to show), so a pure-modules
  PR would be dead code. The label `size:exception` was created on this repo for
  that reason, with the description *"Knowingly larger than a review slice:
  splitting it would ship code that cannot run"*. Slice boundary: PR #9 holds
  `f840ac3` only. The next slice is T3 (FR-RET-04/06/07, click-to-map), then T4
  (FR-RET-05/06, Transpose), then T5 (FR-RET-08, return bake).
- **L9.** User bug report on PR #9, verbatim: *"el listado de fbx esta bastante
  bien resuelto, pero al abrir la vista se abre una ventana nueva con el
  esqueleto que tiene las claves pero no el movimiento y al abrir ese visor la
  tool aimation transpose desaparece del menu de blender"*. Three defects found,
  two of them mine, all three measured before being fixed:
  1. **Frozen skeleton (mine).** `preview_rest` defaulted to `True`, and
     `pose_position = 'REST'` does not evaluate animation at all — the skeleton
     shows in bind pose with its keys sitting right there. The default is now
     `False` (POSE); bind pose became an explicit, opt-in toggle labelled "Bind
     pose", and the panel says outright that it freezes the animation.
  2. **Panel disappears in the viewer window (mine).** `poll` hid the panel
     whenever `context.scene` was the preview scene — which is exactly what the
     viewer window's context scene is. All tool state lives on the *animator's*
     scene, and RNA properties registered on `bpy.types.Scene` exist as empty
     copies on every scene, so drawing them in the viewer window would have
     driven nothing. The preview scene now records its owner in a real
     `preview_owner` PointerProperty (auto-cleared when that scene goes away,
     which a name-based lookup is not), and `props.tool_scene` / `owner_of`
     resolve it for the panel, every operator and the preferences update
     callback. The tool is now reachable from either window.
  3. **Invented in-between poses (Blender's importer, not our writer).** The
     file is genuinely stepped (`KeyAttrFlags = 24836` = CONSTANT), but the
     importer never reads that field: `import_fbx.py:716` says *"Currently,
     linear interpolation is assumed, but FBX does store how keyframes should be
     interpolated"*. `preview._make_stepped` re-asserts CONSTANT on every loaded
     keyframe. Mutation-tested: with that call deleted the sample between keys
     comes back `(0.4714, 0.8047, 0, 0)` — a quaternion the animator never
     keyed — and the interpolation set is `{'LINEAR'}`; with the fix it holds the
     previous key and the set is `{'CONSTANT'}`.
  Handled in the same pass: the viewer tags its windows for redraw (the clock
  advances from a timer while another window is active, so nothing else would
  repaint it), and `_configure_viewports` / `_frame_armature` refuse to touch a
  `Screen` shared with another window — areas belong to the Screen, not to the
  window, so framing or shading the viewer would have rewritten the animator's
  own viewport. `bpy.data.screens.new` and `Screen.copy` do not exist in 5.2.3
  (measured), so a private layout is not something the tool can create.
- **L10.** Smoke evidence after L9: 41 checks (was 27), all green, `ruff check .`
  clean, 22 pure tests green, full suite green. L9+L10 landed as `dccef35` on
  `feat/blender-transpose` (362 insertions), pushed into PR #9. The capture
  builders now rotate about the domain X
  axis, because the first version wrote identity rotations for every key and
  therefore **could not have caught a viewer that shows a frozen pose** — that
  blind spot is why this report reached a human instead of the smoke. Reading the
  evaluated pose of a *non-active* scene proved unreliable in background mode
  (the first read lags, later reads can freeze), so motion is pinned on the
  fcurves with `FCurve.evaluate`, which is deterministic; "the skeleton visibly
  moves in the viewport" now joins the window and the panel drawing as a manual
  check.
- **L11.** Second user report, verbatim: *"error de blender: Python: Traceback
  (most recent call last): ... operators.py, line 126, in execute /
  ok, message = preview.open_window() ... preview.py, line 320, in open_window /
  window.width = _PREVIEW_WINDOW_WIDTH ... AttributeError: bpy_struct: attribute
  "width" from "Window" is read-only"*. Root cause: the viewer sized its window
  through `Window.width` / `Window.height`, both read-only in 5.2, and there is
  no resize operator — so window geometry is simply not something the tool may
  set. Removed with the constants. The traceback also proved `wm.window_new()`
  itself works interactively (it reached the next line), which no headless run
  can show, and that their installed copy at
  `%APPDATA%\...\extensions\user_default\aimation_transpose` was the pre-fix
  build.
  Response to the class of bug, not just the instance: the smoke now pins the
  **whole write surface** the viewer uses. `Window.scene` and `Window.view_layer`
  must be writable; `width/height/x/y` must be read-only (the reason we do not
  set them); `View3DShading.type`, `View3DOverlay.show_relationship_lines` and
  the three `RegionView3D` framing properties must be writable; `tag_redraw()`
  must exist on a real `Area`. Because headless `window_new` fails its poll
  **before** any of those lines run, an extra pin reads `open_window`'s own
  source and rejects any `window.<attr> =` assignment whose RNA property is not
  writable — matched generically, not against a fixed list, so a future
  assignment cannot slip past. Mutation-tested: re-adding
  `window.width = 1000` fails that pin immediately; the committed code passes.
  Also found while measuring this: the type names are `View3DShading` /
  `View3DOverlay`, not `SpaceShading` / `SpaceOverlay` — my first draft of these
  very checks crashed on the wrong name, which is why they now look types up by
  RNA id instead of hardcoding class names.
  `open_window` now also binds `window.view_layer` to the preview scene's own
  view layer, so the viewer's timeline and viewport belong to its scene.
  Smoke: 41 -> **50 checks**, all green; `ruff check .` clean; full suite green.
- **L12.** User change request, verbatim: *"vamos a cambiar un par de cosas, la
  primera y mas sencilla es importar el fbx con fbx(legacy) y activar la opcion:
  automatic bone orientation."* Applied to `preview._import`. Two findings came
  out of checking it rather than just flipping a flag:
  1. **`bpy.ops.import_scene.fbx` already IS the legacy importer** in 5.2.3, and
     the new one is not usable: `bpy.ops.wmf.fbx_import` exists as a name but
     resolving its RNA raises `KeyError: get_rna_type("WMF_OT_fbx_import") not
     found`. So the request reduced to the flag, not to changing the call.
  2. **The flag changes the skeleton's shape, not just its twist** (measured on a
     synthetic capture whose Pelvis offset goes down from the hips): with the
     default the bone spans `head y=90 -> tail y=170`, i.e. pointing UP, and every
     bone's local Y is `(0,1,0)` whatever the bone does; with
     `automatic_bone_orientation=True` it spans `y=90 -> y=10` and downward bones
     get `y=(0,-1,0)`. That is the inside-out skeleton in the viewer.
  Deliberately NOT touched: the application's read bridge
  (`adapters/io/fbx/blender_import.py`) keeps the importer's defaults, because
  every documented FBX round trip (FR-IMP-01/02, FR-EXP-02) was validated against
  the armature-space basis that convention produces. The two paths now disagree
  on bone axes on purpose; **T5 (return bake) has to respect that split**, and the
  smoke pins the flag at the call site so the split cannot drift silently.
  Evidence: smoke 50 -> **52 checks** green; mutation-tested by setting the flag
  back to `False` - both new checks fail, the geometric one reporting
  `head=(0.0, 90.0, 0.0) tail=(0.0, 170.0, 0.0)`. `ruff check .` clean, full
  pytest suite green. S1 rewritten; spec.md v0.7.1; AGENTS.md records both
  findings.
- **L13.** User change request, verbatim: *"necesito que el visor este en las
  opciones de la herramienta aimation, no fuera de ella, debe de estar justo
  debajo del listado de fbx y que esta se escale al abrir mas la pestaña de la
  tool, tambien añade un boton para poder maximizarla, y aqui si, la veremos como
  la esta ahora, en un viewport aparte."*
  The literal reading is impossible, and it was measured rather than asserted: a
  panel is drawn inside a region of type `UI`, while `VIEW_3D` is an **area**
  type, and areas own their regions — so no panel can host a 3D viewport, at any
  sidebar width. `bpy.types.Panel` also has no `maximized` property. Three
  readings were put to the user with their real costs, and the chosen one is:
  **the viewer's controls move into the tool panel, the 3D view stays its own
  window.** That keeps S1's isolation promise intact.
  Implemented: a "3D viewer" box directly under the capture list that states
  `open` / `closed` (found by scanning `window_manager.windows` on every draw via
  `preview.viewer_window()`, never from a remembered reference, so closing the
  window cannot make the panel lie), `Open` / `Open viewer`, a maximize toggle,
  and the existing play/pause, Bind pose and frame slider folded into the same
  box. `open_window` now reuses `viewer_window()` instead of duplicating the scan.
  The maximize button calls `wm.window_fullscreen_toggle` under
  `temp_override(window=viewer)` — verified to exist as `WM_OT_window_fullscreen_toggle`.
  **Honest limits, both measured:** the panel's *widgets* stretch with the
  sidebar, but the 3D view does not scale with the AImation tab (it is a separate
  window — the accepted cost of this option), and `Window` exposes no readable
  fullscreen flag (`parent/scene/workspace/screen/view_layer/x/y/width/height`,
  geometry read-only), so the button is a **blind toggle**, labelled
  "Maximize / Restore" rather than showing a state.
  Evidence: smoke 52 -> **56 checks** green (`no viewer window is open headless`,
  `maximize refuses with a named reason when no viewer is open`,
  `Blender exposes no readable fullscreen state`, `the maximize operator is
  registered`). Headless can prove the refusal path only; the actual fullscreen
  flip is a manual check, like the window itself. S1 rewritten.
- **L14.** User change request, verbatim: *"el botón play no lo necesito, ya
  que puedo hacer play y ver la animación con time slider. la opción máximizar
  no sirve para nada, ya veo el la ventana flotante con el viewport 3d.
  al importar un solo fbx seleccionando import capture, no debe incluir toda
  la carpeta, ya tiene la opción justo arriba para agregar una carpeta entera.
  si el usuario solo quiere añadir un fbx de una carpeta debe poder hacerlo sin
  tener que tener varios fbx que no necesita o no ha querido cargar.
  el visor de frame en la pestaña aimation no es necesario tampoco, es
  información redundante y tiene poca utilidad para el usuario."*
  Four consequences, all applied:
  1. **Play button removed** from the panel. The viewer window's own timeline
     already plays the capture (its scene is the preview scene), so the
     `bpy.app.timers` playback machinery had no remaining caller and was
     deleted honestly: `playback.py` and `clock.py` are gone, together with
     `tests/test_blender_addon_clock.py` (12 pure tests). The clock mirror
     (`preview_frame` <-> the preview scene's `frame_current`) stays: it is
     what keeps scrubbing the viewer's timeline away from the animator's
     playhead. `preview_playing` was removed with the button.
  2. **Maximize toggle removed** (it had been added in L13); the floating
     window is already visible as-is.
  3. **The panel's frame slider removed** — redundant with the viewer window's
     own timeline. The viewer box now holds the open/closed status, `Open`,
     and the Bind pose toggle.
  4. **`Import Capture` is now a single-file path**: it adds ONLY the picked
     file to the list, remembering its exact path (`CaptureItem.path`) and
     never adopting its folder — the capture folder field stays the
     whole-folder workflow. Hand-imported rows survive folder refreshes (a
     folder refresh is the folder's truth: a hand row whose name a folder row
     covers is dropped); a hand row loads from its own path even with a broken
     folder configured, and fails by name when its file vanishes.
  Evidence: smoke 56 -> **60 checks** green; mutation-tested twice — restoring
  the folder adoption fails `Import Capture does not adopt the picked file's
  folder`, and making the refresh drop hand rows fails `a folder row replaces a
  hand-imported row for the same file`. `ruff check .` clean; full pytest suite
  green. S1 and S2 rewritten; spec.md v0.7.3; AGENTS.md pure-module list
  updated.
- **L15.** User change request, verbatim: *"ok, se me ha pasado añadir un botón
  o forma de eliminar de la lista el fbx que considere el usuario.
  y lo mas importante, no se ha implementado en ningún momento dentro la
  pestaña de la tool el esqueleto en a pose para seleccionar el bone que
  conecta con el control que el usuario decida conectar."*
  Two parts. The first is done now: a Remove button (`X` icon) beside the
  capture list drops the selected row. Removing never schedules a load (the
  whole change runs under the rebuild guard — proven by a mutation that fires
  the RNA update and fails `removing a row never schedules a load`), the
  viewer keeps whatever is loaded, the selection follows the removed row's
  neighbour, and a removed folder file is re-listed by Refresh (the folder is
  the folder's truth; only hand-imported rows are gone for good).
  The second part is T3 (S4 + S7, the mapping surface) — it was planned as PR 2
  and had not started; nothing was dropped. Before building it, one interaction
  decision was put to the user (recorded with its answer in L16): where the
  target-control pick happens, given that a modal operator only receives mouse
  events from the window it started in, and the capture skeleton and the
  animator's rig live in DIFFERENT windows.
  Evidence: smoke 60 -> **66 checks** green (mutation-tested on the guard);
  `ruff check .` clean; full pytest green (the known flaky
  `test_ai_hmr2_adapter` timeout fails on `main` too, not ours). S2 rewritten;
  spec.md v0.7.4.
- **L16.** Interaction decision for T3, put to the user verbatim in the
  conversation ("¿cómo elegís el control del rig que se le conecta?" with three
  options and their real costs), answered: **"Buscador en el visor"** —
  *"Clic en el bone de la captura (ventana del visor) → aparece un popup con
  buscador listando TODOS los controles de tu rig (bones + empties) → escribís
  'hand', Enter, listo."* Chosen over click+click+Link and over cross-window
  direct clicking, which depends on unverified modal routing (a modal only
  receives mouse events from the window it started in). T3 started, inline
  route, save point at the user's request:
  1. Pure `blender_addon/aimation_transpose/picking.py` — segment/segment
     closest-point ray-to-bone picking (Ericson RTCD ch. 5), `bpy`-free;
     RED observed, then GREEN: `tests/test_blender_addon_picking.py` 10/10.
     Two of the original test drafts were themselves wrong and were fixed as
     part of GREEN, not the code: two segments lying exactly ON the ray tie
     at distance zero (nearest must win by distance, not by order), and a
     segment parallel to the ray at `y=0.5, z=2` is 2.06 away, never 0.5.
     The code fix was real: a bone whose closest point lies behind the ray
     origin must return `inf`, and `ray_point_distance` must divide by
     `dot(d, d)`, not by its square root.
  2. Mapping RNA in `props.py`: `MappingItem` (`name` = capture bone, `kind`
     BONE|EMPTY, `object`, `target_bone`), `scene.mapping_items`,
     `mapping_active`, `mapping_pending`, `mapping_choice`, and `link_of`.
     Registered on every scene copy like the rest; the smoke passes with it
     (66 checks), `ruff check .` clean.
  Not yet written: `mapping.py` (session activate/finish, grey/pending/green
  colours, links, the `build_choices` collection for the search popup, the
  modal `aimation.map_bones`, `aimation.pick_target`, `aimation.finish_mapping`),
  the panel box and Target-rig field, the colour refresh on
  `preview.load_capture`, the smoke additions, and the S4/S7 acceptance
  rewrite with this picker flow. **Uncommitted working-tree state — the next
  session resumes here, not from scratch.**
- **L17.** T3 completed in the next session. Measured facts that shaped it:
  1. **`BoneColor.custom` is a read-only pointer**, not an assignable colour:
     `color.custom.normal = (r, g, b)` after `color.palette = "CUSTOM"`
     (`is_custom` is read-only and follows the palette; values round-trip
     through 8-bit theme storage, so 0.35 reads back as 0.3529). Both the
     `Bone` and the `PoseBone` side are painted.
  2. **The search popup pattern is Blender's own**: `bl_property` +
     `EnumProperty(items=<dynamic callback>)` + `window_manager.invoke_search_popup(self)`
     returning `RUNNING_MODAL` (read from the bundled
     `addons_core/ui_translate/update_addon.py`, not guessed). One builder
     (`_targets`) feeds both the popup list and the identifier→target table, so
     confirming a choice never parses the identifier back into parts.
  3. **A modal cannot be invoked headless**: `bpy.ops.aimation.map_bones("INVOKE_DEFAULT")`
     prints *"Invalid operator call"* and returns `{'PASS_THROUGH'}` without
     ever reaching `invoke` (no window manager in `--background`). The window
     condition is therefore a plain function, `_refusal(context)`, exercised
     directly by the smoke; the popup and the click gestures stay manual checks,
     like the window itself.
  Design as built: `mapping.py` holds the session (`activate` refusing by name
  without a capture or a rig, forcing `preview_rest` and `show_bone_colors`,
  `finish` returning the viewer to POSE), the colour refresh (grey / amber
  pending / green linked, repainted from links keyed by source bone name), the
  link store (`MappingItem`: kind BONE|EMPTY, object name, target bone), the
  choice builder (target rig pose bones + every EMPTY), and the three operators
  (`aimation.map_bones` modal: click → pending → `aimation.pick_target`
  `INVOKE_DEFAULT`; Esc/right-click or the panel's Finish ends it;
  `aimation.finish_mapping`). The panel gained a Mapping box (target rig field,
  linked count, missing-control count, pending status) and disables the Bind
  pose toggle for the duration of a session; `preview._bind_clock` refreshes
  the colours after every capture load, so a link survives a reload and repaints
  on whichever armature is showing.
  Evidence: smoke 66 -> **90 checks** green, `ruff check .` clean, full pytest
  suite green (including the flaky `test_ai_hmr2_adapter` this run).
  Mutation-tested three ways in one run — removing the `_bind_clock` colour
  refresh, painting pending bones grey, and not forcing REST each failed its
  exact check (`a link repaints green on the reloaded skeleton`, `the bone
  awaiting its control turns amber`, `mapping forces the bind pose`).

L18 (2026-11-01, user report + fix) — **the search popup opened with no rows.**
  Reported verbatim: *"aparece el buscador pero no aparece ningún control ni
  objeto para poder seleccionar."* Root cause: the enum callback rebuilt the
  choice list from the context Blender hands an enum callback, which is not the
  context `invoke` ran with, so the popup could resolve no scene and draw
  nothing. The list and its identifier -> target table are now frozen in
  `invoke` and the callback only reads that snapshot; `invoke` refuses with a
  named reason instead of opening an empty popup. The Mapping box states
  `N control(s) to pick from` or the named blockage (no target rig / not an
  armature / nothing to pick), so an empty popup is never the only evidence the
  animator has.
  Evidence: smoke 91 -> **96 checks** green, `ruff check .` clean, full pytest
  suite green. Mutation-tested: making the callback resolve from its own context
  again fails both `the popup serves its frozen list without a context` and
  `the frozen list survives a context that resolves no scene`. Headless cannot
  evaluate a dynamic enum at all — the callback is never called and the
  registered enum reads empty — so the popup itself stays a manual check.
  Review: native assess over `00bea55`+`d93f619` (`--base-ref c09447f
  --committed-only`) returned tier **medium**, `review_due: false`
  (`under_budget`), so the slice boundary stays at `c09447f` and these commits
  are pending in it.

L19 (2026-11-01, user retest) — **the L18 fix did NOT resolve the report.**
  Reported verbatim: *"sigue sin aparece nada en la lista, lo dejamos aquí para
  siguiente sesión."* Paused here by user decision.
  What the retest proves (this is the valuable part): the popup **still opens**,
  and L18 made ``invoke`` refuse with a named reason when the frozen snapshot is
  empty. So the snapshot was NOT empty — ``_CHOICES`` held at least one entry and
  ``_items`` returned a populated Python list — and Blender still drew no rows.
  That kills L18's root cause as a complete explanation: the callback's context
  was never the only problem, and the smoke's ``96 checks`` green is evidence
  about Python, not about the popup.
  Remaining hypotheses, ranked:
  1. **The identifiers are rejected by RNA.** They carry colons —
     ``BONE:TestRig:hand_ik``, ``EMPTY:ctrl_hand:``, ``UNLINK:-:`` — and an enum
     identifier is a restricted token (ASCII letters, digits, ``-``, ``_``). If
     that is it, every row is dropped silently, Python looks fine, and the popup
     is empty. Minimal probe: rebuild the identifiers colon-free
     (``BONE-<rig>-<bone>``, ``EMPTY-<obj>-``, ``UNLINK--``) — the table is
     frozen in ``invoke`` so ``execute`` never parses them and the change is
     contained to ``_targets`` — and retest interactively.
  2. The dynamic enum is evaluated in a context where it raises, so Blender
     renders nothing (the system console would show it).
  3. ``bl_options = {"REGISTER", "INTERNAL"}`` together with the search popup —
     Blender's own ``update_addon`` operator does not use ``INTERNAL``.
  What to do first next session: read the two pieces of evidence the tool now
  emits — the Mapping box line (``N control(s) to pick from`` must show N >= 1,
  since the popup opened) and Blender's **system console** at the moment the
  popup opens. No further blind redesign without them.
  Headless stays useless here: a dynamic enum is never evaluated under
  ``--background``, so none of these three can be settled by the smoke.
  Commits this session: ``00bea55`` (freeze), ``d93f619`` + ``db53811`` (docs);
  pushed to ``feat/blender-transpose``, PR #9 body current.

L20 (2026-11-04, measured root cause + fix `b044320`) — **the popup was empty
  because the enum callback raised at draw time.**
  Root cause, measured with a GUI probe that invokes the operator the way the
  modal does and quits itself: ``mapping.py`` carried
  ``from __future__ import annotations``. Under that import an operator property
  annotation stays a **string**; Blender evaluates the string later in a
  restricted namespace that holds ``bpy`` but **not this module's globals**, so
  ``items=lambda self, context: _items(self, context)`` raised
  ``NameError: name '_items' is not defined`` on every draw. Blender swallowed it
  and drew zero rows, which is why Python-side evidence was green while the popup
  was empty — the traceback is ``File "<string>", line 1, in <lambda>``, i.e. not
  ``mapping.py``, and that is the whole tell.
  Isolated with an A/B of two throwaway modules: the same operator annotated
  ``choice: bpy.props.EnumProperty(..., items=lambda ...)`` reads as ``str`` with
  the future import and as ``_PropertyDeferred`` without it.
  Fix: the future import is gone from ``mapping.py``, with a comment saying it is
  load-bearing. Every annotation there stays runtime-evaluable (`str | None`,
  `tuple[bool, str]`, builtin generics), so nothing else needed the import.
  Guards: two smoke checks — ``the picker's enum annotation is not a postponed
  string`` and ``the enum callback Blender holds resolves _items in real globals``
  (reads ``annotation.keywords["items"]``; ``_PropertyDeferred`` exposes
  ``.function``/``.keywords`` and is **not** subscriptable, which is what the first
  attempt got wrong). Smoke 96 -> **99 checks** green, ``ruff check .`` clean.
  Mutation test: re-adding the future import fails 3 checks, including both new
  ones. GUI probe after the fix: ``NameError count: 0`` (was 1); snapshot still
  ``2`` entries, status ``{'RUNNING_MODAL'}``.
  **Refuted by measurement, do not revisit:** (a) RNA rejects the identifiers —
  a static enum registered and listed ``A:1``, ``B C``, ``D<E`` and the literal
  ``BONE:Rig_RocketGirl <---------- PROXY:root``, 6/6 kept, so colon-free
  identifiers are unnecessary; (b) ``enum_items`` reading 0 implicates the
  declaration — a minimal hardcoded dynamic enum also reads 0 outside a draw, so
  that measurement proves nothing either way.
  Also measured (L21 groundwork): the user's rig and the capture share one world
  space — both Z-up, origin ``(0,0,0)``, feet at z=0 — ``metarig`` 166 bones /
  2.129 m, ``Rig_RocketGirl <---------- PROXY`` 677 bones / 2.145 m,
  ``AImation Capture Rig`` 25 bones / 1.598 m; ratio ≈ 0.745. The preview scene
  holds **only** the capture armature, so showing the rig there needs an explicit
  link.
  Platform fact recorded in ``AGENTS.md`` (Blender facts block).
  Review: native assess over ``c09447f..HEAD`` (``--base-ref c09447f
  --committed-only``) returned tier **medium**, ``review_due: false``
  (``under_budget``), so the slice stays open and these commits remain pending in
  it.
  Full pytest this session: **1 failed, 492 passed** —
  ``tests/test_ai_hmr2_adapter.py::test_shutdown_terminates_the_worker``, the known
  flaky family, unrelated to the add-on; it **passes standalone**, so the failure
  is not caused by this change.

L21 (2026-11-04, user-approved order: picker first, then the rig in the viewer) —
  **Two things: the mechanism was narrower than L20 claimed, and option A is
  built.**
  (a) **Corrected mechanism, measured in four combinations.** L20 said the future
  import breaks "every operator property". It does not. A throwaway probe
  registered the same class with and without the future import and with the helper
  defined above and below the class:
  ``future_above`` and ``future_below`` both raise
  ``NameError: name '_items_ref' is not defined`` **when the callback runs**, and
  both register cleanly; ``plain_above`` and ``plain_below`` both work. So
  definition order is irrelevant — the future import is the whole cause — and what
  breaks is a **callback written inside the annotation** (a lambda): Blender builds
  it from a namespace without the module's bindings. Names resolved while the
  annotation is *evaluated* are fine, proven twice: a postponed
  ``default=A_DEFAULT, update=_on_folder`` registers, while a postponed
  ``default=THIS_NAME_DOES_NOT_EXIST`` raises at ``register_class``. That is why
  ``prefs.py`` and ``operators.py`` carry the future import harmlessly today, and
  why L20's fix stands but its explanation was tightened in ``AGENTS.md`` and in
  the ``mapping.py`` note.
  (b) **New guard, no Blender needed**:
  ``tests/test_blender_addon_annotations.py`` parses every add-on module and fails
  if a module postpones annotations while a property annotation's callback names a
  module-level global. 10 tests green. Mutation-tested: re-adding the future import
  to ``mapping.py`` fails both the parametrized check and the explicit
  ``test_the_picker_keeps_its_annotation_evaluated_eagerly``.
  (c) **Option A — the target rig is now visible in the viewer during mapping**
  (S4). ``preview.show_target_rig``/``hide_target_rig`` link the rig into the
  preview scene's own ``AImation Target`` collection and force ``REST``;
  ``mapping.activate`` calls it (and refuses with the named reason if it fails) and
  ``mapping.finish`` unlinks it and restores ``pose_position``/``hide_viewport``.
  The rig is linked **in addition** to the animator's collection, never moved, so
  their own viewport keeps drawing it; its mesh stays out because the animator
  needs the control skeleton, not a body that hides it. ``frame_viewer`` now frames
  the union of capture and rig (the rig is taller: 2.136 m against 1.515 m, so
  capture-only framing cut the head off). The Rig field is locked while a session
  runs — switching it mid-session would leave the viewer showing a different rig
  than the picker offers — and the Mapping box states
  ``<rig> is next to the capture, in bind pose``.
  Measured against the user's real file (``RocketGirl_V009.blend`` +
  ``104_2220_070_JACE_REF_04.fbx``): after linking, the PROXY rig's world transform
  is **identical** (translation delta 0.000000, rotation delta 0.000000 deg — it
  has no parent, so no parent-space surprise), both skeletons have feet at z=0, and
  after ``finish`` the rig is out of the preview scene, back in ``POSE``, still in
  the animator's scene.
  Honest caveat: ``pose_position`` is armature-data, not per-scene, so the rig also
  shows bind pose in the animator's own viewport for the duration of a session, and
  a ``.blend`` saved mid-session would keep the extra collection. ``show_target_rig``
  sweeps anything in that collection that is not the current target, so a stale rig
  never survives into the next session, but the pose mode of a rig saved mid-session
  is not knowable and is left alone.
  Evidence: smoke **99 -> 103 checks** green, ``ruff check .`` clean, full pytest
  1 failed / 492 passed where the failure
  (``test_a_timed_out_worker_is_terminated_not_orphaned``, another test of the same
  flaky HMR2 worker-termination family) **reproduces at the pre-session commit
  ``5a4b610``** in a throwaway worktree — pre-existing, not caused by this change.
  Mutation-tested four ways, each caught by exactly one check: not linking the rig,
  not forcing REST, not restoring pose mode, not unlinking at the end.
  Risk lines: both units ``Risk: none`` — display state, restored, with smoke
  coverage. Status: built and green headless, **not yet retested by the animator in
  interactive Blender**, which is also the pending confirmation for L20's picker
  fix.
  Delivery: the open slice (``c09447f..HEAD``) now holds **523 authored code lines**
  (plus 129 doc lines), past the ~400 heuristic, but PR #9 already carries the
  ``size:exception`` the user granted for this feature, so this is one PR as
  decided and no new chain question is raised. Native assess over the same range
  returned tier **medium**, ``review_due: false`` (``under_budget``): the slice
  boundary stays at ``c09447f``.

L22 (2026-11-06, user instruction verbatim: *"sigue con t4"*) —
  **T4 (S5 + S6) is built in the working tree: math green, bake written, not yet
  smoke-verified, not committed.** The session closed on the animator's request to
  persist state, so this entry is the recovery point.
  (a) **The math, measured before it was written.** Six throwaway ``bpy`` probes
  (deleted afterwards, run under ``blender --background --factory-startup``)
  settled every claim the bake leans on:
  ``M_pose = M_parent_pose @ (M_parent_rest⁻¹ @ M_rest) @ M_basis`` holds exactly
  (delta ``0.0``); ``PoseBone.matrix = desired`` reads back at delta ``0.0`` with a
  rotated parent, with ``use_inherit_rotation = False``, with the object at 2x
  scale, and across **all** ``inherit_scale`` modes (FULL/NONE/ALIGNED/AVERAGE/
  NONE_LEGACY) — and ``pb.scale`` stays ``1.0`` in every one of them, which is why
  the bake never keys scale. Zeroing ``matrix_basis``'s translation after that
  setter keeps the world rotation to ``0.0`` deg and returns the head to its
  parent-driven rest position: that is FK "rotate in place".
  ``keyframe_insert`` works while the object lives only in a non-active scene and
  auto-creates the action *and* its slot, which is why the bake detaches the old
  action instead of assigning a hand-made one.
  (b) **Two platform facts that would have silently broken it.** ``FCurve.
  interpolation`` **does not exist** in 5.2.3 (``AttributeError``, the suggestion
  is ``extrapolation``); interpolation lives on ``keyframe_points[i].
  interpolation``, and the default there is already ``BEZIER``. And the **first**
  posed read of a scene that is not the active one is stale: frame 0 came back
  ``0.0436`` off, every later read ``0.000000``, in forward, backward and repeated
  order, and without ``view_layers[0].update()`` reads are stale throughout. One
  priming ``frame_set`` + ``update`` consumes it; ``transpose._show`` is that call.
  A constrained bone's world readback does **not** match what was written (delta
  ``1.0`` measured) because the constraint re-evaluates — correct behaviour, since
  the bake keys the *basis* the constraint consumes.
  (c) **Why ``retarget.py`` has no ``from __future__ import annotations``.** Not
  the picker reason: ``dataclass`` resolves ``KW_ONLY`` through
  ``sys.modules[cls.__module__]``, and a module loaded **by path** (what
  ``tests/`` does for the add-on, whose ``__init__`` imports ``bpy``) is absent
  from ``sys.modules``. With postponed annotations it raised ``AttributeError:
  'NoneType' object has no attribute '__dict__'`` at import time, before a single
  test ran. The note is in the file because the failure reads as a test-harness
  bug otherwise.
  (d) **What is in the tree.** ``blender_addon/aimation_transpose/retarget.py``
  (pure: ``Rigid``, ``offset``/``transfer``/``restore``, ``mode_for``,
  ``wants_rotation``/``wants_position``, ``keyed_frames``, ``MODES``) with
  ``tests/test_blender_addon_retarget.py`` — **21 cases green**, and three
  mutations each caught by exactly the intended tests: ``offset`` operand order
  (2 tests), ``restore`` using ``O⁻¹`` on the left instead of the right (2 tests),
  ``keyed_frames`` truncating instead of rounding (1 test). ``transpose.py``
  (``problem``, ``keyed_frames``, ``bake``, ``AIMATION_OT_transpose``), plus
  ``MappingItem.mode`` and ``scene.mapping_index`` in ``props.py``, the mode preset
  with ``_carries_ik`` and ``resolves`` made public in ``mapping.py``, the
  ``AIMATION_UL_links`` list and the Transpose box in ``ui.py``, and
  ``transpose`` in ``_MODULES``.
  (e) **Two refusals the spec did not name, added because silence is S9.** An empty
  target is refused by name for the bake (S7's empty support is the *picker's*; a
  pose-bone bake cannot key an empty), and a link whose stored object is no longer
  the picked rig is refused rather than baking into a rig the panel does not show.
  Axis-angle bones are refused for any rotation-owning mode: that channel is not
  one the bake can key.
  (f) **Doc defect fixed on the way.** ``S7`` was present **twice** in
  ``## Specs`` (a fuller block and a thinner duplicate), so any reference by
  ``S7`` was ambiguous for a subagent. The duplicate is gone; ``S5`` and ``S6``
  now carry the interface settled above.
  Evidence so far: ``ruff check .`` clean. ``ruff format --check`` is **not** this
  repo's gate — ``props.py``, ``mapping.py`` and ``ui.py`` already differed from it
  at ``HEAD``, and 52 files repo-wide do, so the new modules follow the package's
  existing style instead. Full pytest and the headless smoke have **not** been run
  since these edits.
  Risk line for the unit: ``Risk: 1`` — it writes animation into the animator's
  rig and replaces the rig's action, so a wrong bake destroys work that is not
  otherwise recoverable; that is why the rollback restores the previous action,
  every pre-bake basis, and removes the half-built action, and why the bake keeps
  the previous action with ``use_fake_user``.
  Remaining, in order: extend ``blender_addon/tests/headless_smoke.py`` (103 ->
  ~122 checks; the anchor being a **twin armature sharing ``source.data``**, which
  makes ``O`` the identity so the baked poses must equal the source's at every
  frame, plus rest-frame identity, ``T(f2)·T(f1)⁻¹ == S(f2)·S(f1)⁻¹``, keys only at
  source frames, BEZIER, ``POSITION`` for a parentless root, ``FULL`` for an IK
  stub, an unmapped bone untouched, each refusal by name, fake-user retention, the
  clock restore, and the operator registration); then full pytest, the work-unit
  commit, ``gentle-ai review assess`` over it, the user's install-directory and zip
  re-sync, and one Blender restart plus the interactive retest the animator has
  been doing after every sync.
  Delivery: the open slice still starts at ``c09447f``; nothing of this is committed,
  so it holds no new boundary.

L23 (2026-11-08, user instruction verbatim: *"Retoma donde nos quedamos"*) —
  **T4 verified and committed: the bake is green headless.**
  (a) **The smoke grew 103 -> 143 checks**, built on two fixtures that make the
  formula falsifiable:
  ``twin`` shares the capture's armature data, so ``O`` is the identity and every
  baked local rotation must equal the capture's own; ``mirror`` is a hand-built
  rig whose bones point along +X instead of the capture's -Y, so ``O`` is a real
  rotation that does **not** commute with the capture's X-axis spin. Covered:
  every refusal by name (unbound window, no rig, non-armature, nothing mapped,
  an all-empty mapping, a vanished control, a link pointing at another rig,
  axis-angle, two links on one control, no capture); the five S6 presets
  (root -> ``POSITION``, FK -> ``ROTATION``, IK target -> ``FULL``, IK carrier ->
  ``FULL``, and a re-pick keeping the animator's own mode); and the bake itself —
  action named ``<rig> Transposed``, previous action kept with ``use_fake_user``,
  keys only on the capture's frames, all ``BEZIER``, the twin's channels equal to
  the capture's component-wise, an identity basis on the capture's rest frame,
  the root keying location and never rotation, an FK link keying rotation and
  never location, the clock restored; on the mirror, the identity basis at the
  rest frame (the anchor of ``S_rest · O == R_target_rest``), the root at its own
  rest position, ``B_target(f) = O⁻¹ · B_source(f) · O`` per bone, a fixture check
  that the bind really turns the basis (> 0.1) so the conjugation cannot pass
  vacuously, and an unmapped control keeping its pose and getting no keys.
  (b) **Measured platform fact, wider than L10's note.** Reading the *evaluated
  pose* is unreliable in ``--background`` for **both** scenes, not just the
  non-active one: the capture's Pelvis at frame 10 read back as ``-90°`` instead
  of ``45°`` and the mirror's as ``135°``, i.e. garbage in both. That killed the
  first version of the "the motion arrives" check (drift ``21.5``) and the fix was
  to prove the claim where it is exact — on the fcurves — via the algebraic form
  ``B_target = O⁻¹ · B_source · O``, which is what ``T = S·O`` reduces to once
  both poses are written through Blender's pose relation. Worth keeping: this is
  the third time a channel-level formulation beat a depsgraph read here.
  (c) **Mutation-tested, 9 mutations, 6 caught by exactly their intended checks:**
  offset operand order (rest anchor + both conjugations), ``transfer`` -> ``restore``
  (same three), mode ownership ignored (the two channel checks), no
  ``use_fake_user`` (previous-action retention), ``LINEAR`` keys (the BEZIER
  check), IK preset never ``FULL`` (both preset checks).
  **Three survived, and that is recorded rather than papered over:**
  1. *Clock not restored* — the redundant ``owner.preview_frame = saved["clock"]``
     is masked by the preview scene's own frame-change handler (``show_frame``
     fires it, and the handler writes the clock back), so the **outcome** the
     check pins is restored either way and that line is not independently
     observable. The outcome is what the animator can see, so the check stays.
  2. *FK rotate-in-place skipped* (the ``matrix_basis`` translation zeroing) — its
     effect is a **world position** of children, readable only from the evaluated
     pose, which (b) proves untrustworthy headless; the final channels are
     identical because ``_prune`` restores the FK location and only rotation is
     keyed. Honest limit: the zeroing is measured (L22) and documented, not
     smoke-proven.
  3. *Unmapped bones not restored* — the fixture's unmapped control is never
     written during the bake, so "restored" and "never touched" are
     indistinguishable there. The branch stays because S5 names it and it protects
     a future bake that writes more; the check proves the acceptance, not that
     line.
  (d) **Evidence:** smoke **143 checks green**; ``ruff check .`` clean; full pytest
  **526 tests** — one full run green (exit 0) and a second run failing only
  ``tests/test_ai_hmr2_adapter.py::test_a_timed_out_worker_is_terminated_not_orphaned``,
  the known flaky HMR2 worker-termination family that L21 already reproduced at
  the pre-session commit ``5a4b610``, unrelated to the add-on.
  (e) **Risk: item 1** — the bake writes animation into the animator's rig and
  replaces its action, so a wrong bake destroys work that is not otherwise
  recoverable; that is why the rollback restores the previous action, every
  pre-bake basis and removes the half-built action, and why the previous action is
  kept with ``use_fake_user``.
  (f) **Landed as ``513ab00``** (9 files, 1482 insertions, 20 deletions), code and
  tests and docs together, on ``feat/blender-transpose``. Native assessment over
  the open slice ``c09447f..513ab00``: ``risk: medium``, ``changed_paths: 12``,
  ``changed_lines: 2222``, ``review_due: false``, ``review_due_reason:
  under_budget``. Raised with ``--escalate-item 1`` because of (e) and the same
  slice then read ``risk: high``, ``review_due: true``,
  ``review_due_reason: high_risk``, so native review takes the slice on the
  animator's consent.
  Remaining: the user's install-directory and zip re-sync, one Blender restart, and
  the interactive retest - which is also still the pending confirmation for L20's
  picker fix and L21's rig-in-viewer.

L24 (2026-11-14, user instructions verbatim: *"lee solo la parte del addon de
  blender que es donde estamos centrados, no hace falta leer el proyecto completo
  en esta sessión"*, then *"si"* to running the held START) —
  **T4's independent verifier ran, found one blocker, and the blocker is fixed in
  `8e8e593`.**
  (a) **The native review of the open slice was declined by the user**, candidate
  scoped: a fresh selectorless STATUS produced lineage `review-f12466e2bd886bbb`
  over target `sha256:492c7245...` (`a1ed749..fae5aff`, 9 paths, 1510 lines,
  `risk: medium`), its consent envelope was relayed complete, and the exact
  `--consent declined` invocation ran once and returned
  `consent: declined_this_candidate`. No review record exists, RDD stays on, and
  the next medium/high candidate asks again. The START tokens recorded in the
  previous session were **not** reused: they belonged to another lineage and a
  different base tree, and a fresh preflight is the only honest entry.
  (b) **The verifier's blocker** — a failed bake left the half-built Action
  behind, under `<rig> Transposed`. `transpose.py` bound `fresh` only when
  `_write` returned, so the `except` handler called `_rollback` with `None` while
  the action `keyframe_insert` had already created still hung off the rig: the
  previous action came back, every pose basis came back, the half-built action
  survived with `users=0`, and each retry accumulated another. Reproduced twice
  on 5.2.3 without injecting anything, through the axis-angle path: `problem()`
  refuses axis-angle only for rotation-owning modes, correctly, but
  `_restore_rotation` restored a POSITION-linked bone's rotation with
  `to_euler`, which raises `Matrix.to_euler(): invalid euler order 'AXIS_ANGLE'`.
  **Fix:** `_created` reads the action off the rig when the caller's variable is
  still `None`, and `_restore_rotation` writes axis-angle through
  `rotation_axis_angle` (a POSITION link legitimately must restore rotation it
  never drives, so refusing the whole bake for a legal control was the wrong
  answer). The `problem()` refusal for axis-angle under a rotation-owning mode
  stays: that channel would be keyed into nothing.
  (c) **RED then GREEN, observed.** RED with both new smoke checks failing on the
  unfixed code (`Bake failed: Matrix.to_euler(): invalid euler order
  'AXIS_ANGLE'` and `left over {'Mirror RigAction'}`); GREEN after the fix.
  (d) **Evidence:** smoke **143 -> 149 checks green**, `tests/test_blender_addon_retarget.py`
  **21 -> 23 cases** (the verifier's offset-preserves-motion property and the
  `keyed_frames` rounding edges), `ruff check .` clean, full pytest **exit 0**.
  Verifier's own runs, for the record: full suite 526 green, `ruff` clean, smoke
  143 green at `fae5aff`, and all 103 baseline smoke labels still present and
  green at HEAD.
  (e) **Risk: item 1.** The fix is in the bake's rollback path, which exists
  precisely because a bake replaces animation the animator cannot recover
  otherwise.
  (f) **Environment, not the change:** `C:\Users\josea\AppData\Local\Temp\pytest-of-josea`
  has an unreadable ACL (even `takeown` is denied), so every `tmp_path` test
  ERRORs; the suite is green with `TEMP`/`TMP`/`TMPDIR` pointed at a fresh folder.
  That directory needs an elevated removal. One full-suite run also reported
  `test_ai_hmr2_adapter.py::test_shutdown_terminates_the_worker` (the same flaky
  worker-termination family L21 reproduced at baseline); three runs at `a1ed749`
  and three at HEAD were green while the machine was idle.
  (g) **Left open as advisories, not fixed:** `_carries_ik` is consulted only for
  `kind == "BONE"` links, so an EMPTY that is an IK target presets `ROTATION`
  although the bake never uses an EMPTY link's mode; and a second successful bake
  is named `<rig> Transposed.001` by Blender's uniquifier.
  Remaining unchanged: install/zip re-sync, one Blender restart, the interactive
  retest (Transpose, L20's picker popup, L21's rig in the viewer), and
  `spec.md` FR-RET-05/06 for the settled T3/T4 interface.
  (h) **Recheck: blocker FIXED, no new defect.** A fresh scratch of `84dd34d`
  reproduced the failure on the *first* `_key` (action created, zero keys) and
  again *before* any action existed (inside `_show`): in both the leaked set is
  empty, the previous action comes back by identity, every pre-bake basis comes
  back, and an action that never existed is not over-deleted. The stray `.001`
  drift is gone — after two rolled-back failures a successful bake takes exactly
  `<rig> Transposed`. The realistic axis-angle path now bakes
  (`problem() == ''`, location-only keys, no rotation fcurve on that bone, scale
  still 1.0) and the animator's rotation survives
  (`(1.22173, 0, 1, 0)` -> `(1.221731, 0, 1, 0)`). The refusal for axis-angle
  under `ROTATION` and under `FULL` is intact. **One numeric side effect worth
  knowing rather than fixing:** `Quaternion.angle` normalises to <= pi, so a
  stored axis-angle past 180 deg is rewritten the short way round (350 deg about
  -X reads back as 10 deg about +X) — same pose, different numbers, no NaN, and
  only reachable for a POSITION link on an axis-angle bone. The `.001` advisory
  in (g) stands as Blender's normal uniquifier on a second *successful* bake,
  which is what the earlier observation actually was: a symptom of the stray
  action, not a separate defect.

L25 (2026-11-14, user instruction verbatim: *"sincroniza"*, then *"no aparece en
  ningún momento el listado de huesos o controles del rig al seleccionar el
  esqueleto para hacer el retarget"*) —
  **Install synced and its load verified; the interactive retest found the
  control popup does not open, and the diagnosis is OPEN.**
  (a) **The install directory had never carried T3/T4.** `...\extensions\
  user_default\aimation_transpose` was dated 2026-11-04 and was missing
  `transpose.py` and `retarget.py` entirely, so the Transpose button had never
  existed in the animator's Blender. Synced 12 files, stale `__pycache__`
  (cpython-313, the install runs 3.14) removed, SHA-256 compared both ways:
  0 mismatches, 0 extra, 0 missing.
  (b) **The load is proven, not assumed.** A plain `--background --python <probe>`
  shows `sys.modules["bl_ext.user_default.aimation_transpose"].__file__` pointing
  at the install path, `transpose.py` carrying both `bake` and the L24 `_created`,
  `retarget.restore` present, and all five operators resolving through
  `get_rna_type()`. Two traps cost real time and are worth keeping: `--enable-extension`
  is **not** a valid CLI argument in 5.2.3 (Blender reports *"unknown argument,
  loading as file"* and exits 1, so a check built on it proves nothing), and
  `Get-ChildItem -File <dir> -Include '*.py'` without `-Recurse` copies **zero**
  files while reporting success — only the hash comparison caught it.
  (c) **The open defect.** With `Map bones` active and the viewer focused,
  clicking a capture bone opens no control popup. By design there is no bone list
  in the panel at all (`ui.py:121-170` draws a count and the link list, the latter
  only once something is linked); the popup is the tool's only listing surface, so
  this blocks mapping entirely. The click path has exactly four exits, and each
  writes a distinguishable line into the panel status (`ui.py:193`):
  *"No capture bone under the cursor"* (`mapping.py:474-478`, picking failed),
  *"<bone>: pick its control"* (`mapping.py:481`, the modal armed the bone but
  `pick_target.invoke` cancelled before `invoke_search_popup` — context or empty
  list), *"This viewer window is not bound to a working scene"*
  (`mapping.py:360-362`, `props.tool_scene` returned `None`), or no new line at
  all (the modal never reached the LEFTMOUSE branch).
  **Not yet determined which.** The identifying question was asked and the user
  stopped the session before answering it, so no fix was attempted and no code
  was touched in this entry.
  (d) **Suspicions to check first, in this order:** `region_2d_to_origin_3d` is
  fed `event.mouse_x/mouse_y`, which are **window** coordinates, while
  `bpy_extras.view3d_utils` expects **region** coordinates
  (`mapping.py:558-560`) — the two only coincide when the 3D view's WINDOW region
  sits at the window origin, which is exactly false once a header exists;
  `_pick`'s `threshold` may be too tight to hit a bone at all
  (`mapping.py:531-540`); and `invoke_search_popup` is reached through
  `bpy.ops.aimation.pick_target("INVOKE_DEFAULT")` from inside another modal's
  handler (`mapping.py:482`), a context nesting no headless run exercises.
  (e) **Honest state:** `feat/blender-transpose`, HEAD `ac87acf`, tree clean,
  5 commits ahead of `origin`, nothing pushed, no PR. Untested interactively after
  the sync: the Transpose button, L20's popup, L21's rig-in-viewer.

L26 (2026-11-22, user instruction verbatim: *"ya aparece el listado de bones,
  reduce la lista a solo los bones que no son deformables, no necesitamos todos
  los bones del rig"*) —
  **The control picker now offers non-deform bones only.**
  (a) **The popup works.** The user reports the list now opens after the install
  sync, so L25(c) is resolved by a sync that finally carried `mapping.py` from
  this branch, not by a code change. L25's three suspicions are closed as
  unproven and irrelevant: nothing in `mapping.py` was edited to fix it.
  (b) **The change:** `mapping._controls(rig)` returns the rig's pose bones whose
  datablock carries `use_deform = False`, and `_targets` iterates that instead of
  `rig.pose.bones`. A control rig marks what the animator grabs with
  `use_deform = False` and what skins the mesh with `True`, so the old list
  buried a dozen controls under a hundred deform bones. Only the *offer* is
  filtered: a link already naming a deform bone still resolves, still paints and
  still bakes, and its **Remove link** entry still appears.
  (c) **Honest failure moved with it.** `problem()` used to refuse only when the
  rig had no bones at all; with the filter that would have let an all-deform rig
  reach `pick_target` and report the generic *"No controls available"* while the
  rig in fact has sixty bones. It now names the real reason:
  *"<rig> has no non-deform controls and the file has no empties"*. The empties
  clause is deliberate — every `EMPTY` in the file is still a legal target, so
  with one around the picker is not blocked and there is nothing to refuse.
  (d) **RED then GREEN, observed.** RED: three new smoke checks failed on the
  unfixed code, and their output is the evidence —
  `[('BONE:Test Rig:hand_ik', ...), ('BONE:Test Rig:hand', ...),
  ('EMPTY:ctrl_hand:', ...)]` with the deform `hand` in the list, and
  `[('BONE:Deform Only:skinned', ...)]` with no refusal. GREEN after the change.
  (e) **Evidence:** smoke **149 -> 152 checks green**, full pytest **exit 0**,
  `ruff check .` clean. The fixture gained both bone kinds (`hand_ik`
  `use_deform = False`, `hand` `True`) and a second all-deform rig, built before
  the fixture's empty exists — that ordering is load-bearing, because any empty
  in the file unblocks the picker.
  (f) **Risk: none.** The filter narrows what a list offers; it touches no
  stored data, no link resolution, no bake channel and no contract another
  consumer reads. The smoke pins both directions (control offered, deform not)
  and the refusal.
  **Not yet: an interactive confirmation.** The user still has to restart Blender
  after the re-sync and see the shorter list.

L27 (2026-11-22, user instruction verbatim: *"perfecto, necesecito ahora que
  cuando paso el ratón por encima de un bone aparezca el nombre sobre de este,
  para saber que bones estoy conectando a que y no ir a ciegas"*) —
  **The bone under the pointer is named in the viewport during a mapping
  session.**
  (a) **Why a modal carries the fact.** A `SpaceView3D` draw handler has no way
  to ask Blender where the mouse is, so the mapping modal — which already
  receives `MOUSEMOVE` and returns `PASS_THROUGH` for everything it does not
  own — writes the position into `mapping._HOVER` and the overlay reads it on the
  next redraw. Orbit, pan and zoom keep working because the move branch still
  passes through; the region is only tagged for redraw when the *label* changes,
  so dragging along one bone does not repaint at mouse-move rate.
  (b) **What it names.** `_hover_at` tries the capture first, because that is
  what a click arms and the label has to answer "which bone am I about to map";
  the target rig is the fallback, since its controls sit in the same viewport. A
  capture bone is labelled with its own name, a rig control with
  `<object>: <bone>` — control rigs reuse bone names across sides and a file may
  hold more than one rig. `_bone_under` gained an optional armature argument for
  this; its default is still the capture, so arming a click can never name a rig
  bone by accident.
  (c) **The label lives only inside the session.** `finish()` clears it, and
  arming a bone clears it too: the popup owns the pointer from that moment, so a
  frozen label would name a bone nobody hovers. Outside a session `_HOVER` is
  empty and the handler returns on its first line, which is what keeps the
  overlay out of the animator's own viewport — the handler is registered on the
  space type, so it genuinely runs for every 3D view on every redraw.
  (d) **Measured, because a wrong API call surfaces in front of the animator:**
  `blf.size` takes **exactly two arguments** in 5.2.3 (the three-argument form
  raises `TypeError`), `blf.color` five, `blf.position` four, and
  `SpaceView3D.draw_handler_add/remove` both exist and work in `--background`.
  The text is drawn twice with a one-pixel offset instead of leaning on a shadow
  API.
  (e) **RED then GREEN, observed.** RED: `AttributeError: module
  'aimation_transpose.mapping' has no attribute '_hover_text'`. GREEN after the
  change. **Evidence:** smoke **152 -> 158 checks green**, full pytest **exit 0**
  (three consecutive green runs), `ruff check .` clean.
  (f) **Honest limits, not defects.** The drawn pixels are a manual check, the
  same posture the viewer window already has: no window manager exists in
  `--background`, so neither the projection nor the glyphs can be observed
  headlessly. Pinned instead are the naming rule, the empty default, the clear on
  finish and the handler's early return, because those are the ways this rots
  while every screenshot still looks right.
  (g) **Environment note:** one full-suite run reported a failure immediately
  after the Blender smoke and I did not capture which test it was, so it is not
  claimed as a flake; three consecutive runs afterwards were green with an idle
  machine, which is the same load-sensitive `test_ai_hmr2_adapter.py`
  worker-termination family recorded in L21 and L24.
  **Not yet: an interactive confirmation** — the user must restart Blender and
  hover a bone.

L28 (2026-11-22, user report verbatim: *"no aparece ningún texto con el nombre
  de ninguno de los bones, ni del rig ni del esqueleto con la animación al pasar
  el ratón sobre ellos."*) —
  **The overlay was registered but its callback could never draw.**
  (a) **Root cause, measured on Blender 5.2.3.** `draw_handler_add` invokes a
  callback with exactly its stored `args` tuple. Registering with `args=()`
  passes **zero** arguments; the initial `def _draw_hover(_space, context)`
  therefore raised `TypeError` on every redraw. Blender swallowed that callback
  exception, leaving no label and no visible traceback. The initial headless
  smoke called it with two fabricated arguments, so it certified the wrong
  contract. The official 5.2 modal-draw template passes `(self, context)` in
  `args`; an interactive GUI probe measured the zero-argument registration and
  captured the handler drawing `PROBE OK`.
  (b) **Fix.** `_draw_hover()` now takes no parameters and reads the active
  region, 3D space and window from `bpy.context` during the callback. It gates
  on `preview.viewer_window()` so the handler registered on the `SpaceView3D`
  type paints only in the capture viewer, not in the animator's viewport.
  `preview.tag_viewer_redraw()` is the shared redraw path, called when the
  tracked label changes and when it is cleared.
  (c) **The hover ray also had a coordinate offset.** `event.mouse_x/y` are
  window-relative, while `view3d_utils` expects coordinates relative to the
  `WINDOW` region. Blender 5.2.3 measured `region.x/y` as window-relative too
  (default Layout: area and region at `(2, 87)`), so `_region_local` subtracts
  that origin. This corrects the shared ray used by both hover and click-to-map;
  the installed-GUI probe projected the probe bone, tracked it back as
  `L_Ankle`, and captured the label next to the bone.
  (d) **RED then GREEN, observed.** Before the fix, the draw-contract smoke
  failed and `_hover_region` was absent. Afterward, Blender smoke **158 -> 160
  checks green**, `ruff check .` clean. One full pytest run failed only
  `tests/test_ai_hmr2_adapter.py::test_a_timed_out_worker_is_terminated_not_orphaned`;
  that test passed isolated and the full suite then passed (exit 0).
  (e) **Installed copy and GUI evidence.** The 12 install files have matching
  SHA-256 hashes. A separate Blender 5.2.3 GUI process loaded
  `mapping.py` from the actual install directory; its registered draw handler
  rendered the `L_Ankle` label in the captured viewer screenshot. The user's
  Blender process was already running during the sync, so its in-memory module
  is still old: restart Blender before retesting.
  (f) **Risk: none.** This is a visual aid and a correction to the shared
  pointer-ray coordinate conversion; it changes neither stored mappings nor
  bake behavior. The headless smoke pins the callback contract and coordinate
  conversion; the installed interactive screenshot proves the draw path.
  **Landed as `74aa150`.** The user's Blender process is still running with the
  old in-memory module, so **the user's interactive confirmation remains
  pending** after restarting Blender.

L29 (2026-11-22, user instruction verbatim: *"perfecto, añade también el
  nombre al pasar sobre los bones/controles del rig"*) —
  **Hover labels now identify whichever armature bone is closest to the pointer.**
  (a) **Root cause.** `_hover_at` returned the capture as soon as it fell within
  its generous pick radius, without comparing the rig. Because both armatures
  are shown in the same viewer, nearby bones could make the capture steal the
  cursor even when the ray was closer to a rig control.
  (b) **Fix.** One viewport ray is compared against both armatures' bone
  segments transformed into world space; the closest in-radius hit supplies the
  label and world midpoint. This lets the rig win when its control is nearer
  while preserving the capture label when the capture is nearer. Rig names stay
  qualified as `<object>: <bone>`.
  (c) **RED then GREEN, observed.** RED: the new smoke fixture places the rig
  control 0.06 units from the ray and the capture bone 0.09 units away; old code
  returned `CaptureBone`. GREEN: the same case now returns
  `Target Rig: Foot_CTRL`, and a second check confirms a nearer capture still
  wins. The fixture uses the public mapping path with a fixed ray and two
  synthetic armatures.
  (d) **Installed GUI proof.** Blender 5.2.3 loaded `mapping.py` from the
  installed extension directory. With a capture at x=0 and `Foot_CTRL` at x=0.15,
  the projected cursor ray between them produced `Target Rig: Foot_CTRL`; the
  screenshot showed the qualified label beside the rig bone.
  (e) **Evidence:** smoke **160 -> 162 checks green**, full pytest exit 0,
  `ruff check .` clean. The 12 installed `.py`/`.toml` files match source by
  SHA-256.
  (f) **Risk: none.** This changes only hover feedback, not stored links,
  click-to-map selection or bake behavior. The existing capture-first click
  path is unchanged.
  **Landed as `6a13d02`. Not yet:** the user's interactive confirmation in the
  actual project file.

L30 (2026-11-22, user report verbatim: *"aparecen los nombre de todos los
  huesos del rig, incluso los no visible"*) —
  **Hover now considers only bones Blender can show in the viewer.**
  (a) **Root cause.** `_hover_at` iterated every `armature.data.bones` entry,
  including hidden bones, so a hidden rig bone could be the closest geometric
  hit and receive a label despite having no visible counterpart.
  (b) **Measured API semantics on Blender 5.2.3.** `PoseBone.hide` hides the bone
  outside Edit Mode; `Bone.hide` hides it in Edit Mode. Bone collections expose
  `is_visible_effectively`, which accounts for hidden ancestors and solo state.
  A bone with no collection membership remains visible by default; membership in
  multiple collections is visible if any membership is effectively visible.
  The viewer's view layer also determines whether the armature object itself is
  visible.
  (c) **Fix.** `_visible_bones` applies the hide flag for the armature's current
  mode and filters out bones whose collections are all hidden. `_hover_at`
  skips armature objects hidden from the viewer's own view layer before comparing
  their world-space segments.
  (d) **RED then GREEN, observed.** RED: the existing nearer-control case now
  included a hidden bone exactly on the ray and returned
  `Target Rig: HiddenCollection` instead of the visible `Foot_CTRL`. GREEN:
  hidden pose bones and all-hidden-collection bones are excluded in object mode;
  an edit-hidden bone is excluded in Edit Mode; the visible rig control still
  wins, and a nearer capture still wins. The smoke additionally uses real
  Blender PoseBone and BoneCollection RNA to pin both hide mechanisms.
  (e) **Evidence:** Blender smoke **162 -> 165 checks green**; full pytest
  passed after the known `test_ai_hmr2_adapter.py::test_a_timed_out_worker_is_terminated_not_orphaned`
  failure reproduced green in isolation; `ruff check .` clean.
  (f) **Installed GUI proof.** Blender 5.2.3 loaded the actual installed
  `mapping.py`, with `HiddenPose.hide = True` and `HiddenCollection` effectively
  hidden. At a ray passing through both hidden bones, `_track_hover` returned
  `Target Rig: Foot_CTRL`, and the screenshot showed that label beside the
  visible control. The 12 installed `.py`/`.toml` files hash-match source.
  Blender was running during the sync, so the user's current process must restart.
  (g) **Risk: none.** This narrows only transient hover candidates; it does not
  alter target choices, stored links, click-to-map behavior or bake data.
  **Landed as `94119fa`.** The user's Blender process was open during sync; the
  hidden-bone behavior was later **confirmed interactively in L31**.

L31 (2026-11-22, user confirmation verbatim: *"confirmado, los husos ocultos ya
  no muestran etiquetas"*) — **L30's interactive acceptance is confirmed.** Hidden
  bones no longer receive hover labels in the user's project.

L32 (2026-11-28, user request verbatim:
  *"vamos a hacer unos cambios para que el addon sea lo mas sencillo de usar
  para el animador/usuario, ahora mismo es poco claro y tedioso.
  Vamos a hacer las dos siguientes funcionalidades:
  1. para el retarget, cuando seleccionamos un hueso del esqueleto importando
  con la captura con el ratón, inmediatamente despues podremos seleccionar con
  ctrl+click un control al que hacer el retarget.
  2. en el listado del addon, debemos tener, columna con nombre del control del
  rig, seguido columna con nombre del bone del esqueleto importado, otra columna
  como esta ahora, con, translate, rotation o full.
  El usuario debe poder cambiar el nombre del control y el nombre del bone al
  que esta haciendo el retarget, haciendo click sobre el nombre debe aparecer
  un listado de los controles del rig o de los bones del esqueleto importado,
  según corresponda.
  En el listado del addon con esta información nombres de controles y nombres
  de huesos, debe poderse borrar lineas o añadirlas para darle al usuario mas
  control a la hora de hacer el retarget."*) —
  **S4/S7 expanded; T3 remains in progress, route inline.** The normal click on a
  source followed by Ctrl-click on a rig control replaces the popup as the
  direct mapping gesture; searchable selectors remain for editing either name
  in the list and for Add. Empty targets remain available in the target selector
  to preserve S7. The two requests share the existing `MappingItem`, `link`,
  modal and `AIMATION_UL_links` behavior, so they are one integrated unit with
  no Writer trigger.
  (a) **One gesture, one state.** `_mapping_click(owner, window, x, y, ctrl)` now
  owns both steps: a normal click arms the capture bone under the pointer, and a
  Ctrl-click resolves the visible non-deform control under the pointer into a
  link. The modal stays a thin event router that hands every `LEFTMOUSE` press to
  it, so the two paths cannot drift apart. `link()` gained an optional `item=`
  parameter so editing a row rewrites that row instead of appending a duplicate,
  and a freshly created row selects itself (`mapping_index`), which is what makes
  Remove act on what the animator just made.
  (b) **The table edits in place.** `AIMATION_OT_edit_mapping` serves one frozen
  `_EDIT_CHOICES` snapshot through `_edit_items` for three fields - `TARGET`,
  `SOURCE` and `ADD` - so the searchable popup that used to be the mapping
  gesture now only corrects a name or fills a new row. `AIMATION_OT_remove_mapping`
  deletes the selected row; both refuse while `scene.mapping_active`. Labels fall
  back to `(empty)`, `(missing)` and `Choose ...` so a half-built row never reads
  as a working one.
  (c) **Measured layout fact worth keeping.** An operator drawn from a `UILayout`
  inherits that layout's operator context, and a selector opened from the sidebar
  needs one that reaches the window: the row selectors now set
  `INVOKE_REGION_WIN` and Remove sets `EXEC_REGION_WIN` explicitly, pinned by the
  smoke. Three readable columns also do not fit the default sidebar, so the
  Transpose box sets `ui_units_x = 16` with `0.32` / `0.58` column splits; a GUI
  probe against the installed module rendered all three headers and both
  `+` / `X` buttons legibly. **Superseded by L33:** `ui_units_x` does not widen a
  panel, it forces the width of every item in the layout and shredded the animator's
  sidebar in the real 280 px region; the box was removed and the columns are split
  as fractions of the width the region actually has.
  (d) **Incomplete rows do not abort the bake.** `mapping.unresolved()` counts
  rows with no target, `transpose._links` skips them, and the bake proceeds on
  the valid links while `transpose.problem()`'s existing zero-valid-link refusal
  stands. This replaced an earlier draft that blocked Transpose for any draft row.
  (e) **RED then GREEN, observed.** The new smoke checks failed on the unfixed
  code before their fixes: a created row left `mapping_index` at `-1`, and the
  row selectors drew with the caller's default operator context instead of the
  explicit one. Both are green now.
  (f) **Evidence:** Blender smoke **165 -> 182 checks green**, `ruff check .`
  clean, `git diff --check` clean, full pytest **exit 0**. One full run failed only
  `tests/test_ai_hmr2_adapter.py::test_a_timed_out_worker_is_terminated_not_orphaned`;
  that test passed isolated and the suite then passed, the same load-sensitive
  family recorded in L21, L24, L27 and L28.
  (g) **A GUI probe drove the real installed module**: one `_mapping_click` with
  `ctrl=False` armed `CaptureFoot`, the next with `ctrl=True` reported
  `CaptureFoot -> Control Rig: Foot_CTRL`, the stored row read
  `('Control Rig', 'Foot_CTRL', 'POSITION')`, and the panel screenshot showed the
  three columns plus the Add and Remove buttons. The search popup itself stays a
  manual check for the reason L18 recorded: a dynamic enum is never evaluated
  under `--background`.
  (h) **Risk: none.** The unit reworks transient mapping state and its panel
  controls; it changes no stored file format, no export path and no contract
  another consumer reads, and 182 smoke checks pin both the gesture and the
  table.
  (i) **Landed as `18fa2c8`** (6 files, 822 insertions, 107 deletions). Native
  assess over `fc6581b..18fa2c8` returned `risk: medium`, `changed_paths: 6`,
  `changed_lines: 929`, `review_due: false`, `review_due_reason: under_budget`, so
  that boundary stays open with this commit pending in it and no review was
  started.
  Remaining unchanged: T3 stays `in progress` until the animator restarts Blender
  after the install sync and confirms the two gestures and the row editing
  interactively; that retest also carries the pending confirmations for L20's
  popup, L21's rig in the viewer and the Transpose button itself.

L33 (2026-11-28, user report verbatim: *"el menú de aimation no se ve bien"*, with a
  screenshot of the sidebar) — **the panel was broken by its own width control;
  fixed.** Diagnosis: the animator's screenshot showed clipped labels, large empty
  gaps, the `Rig` field reading its `Object` placeholder, the three headers cut at
  the right edge and an empty search field at the bottom. L32 had set
  `layout.ui_units_x = 16` (and the same on the Transpose box) to make the three
  columns fit. `UILayout.ui_units_x` is documented as *"Fixed size along the X for
  items in this (sub)layout"*: it does not widen a panel, it forces the width of
  **every item the layout builds**, so in the sidebar's real width it stretched
  items past the region, pushed the headers off the edge, and left the layout tall
  enough to scroll. `Panel.bl_ui_units_x` would not have helped either — it only
  sizes popup panels.
  (a) **Reproduced in the real sidebar, not in a popup.** `bpy.ops.wm.call_panel`
  draws a wide popup and never shows this defect, so the probe rebuilds the actual
  sidebar: `preview.preview_scene()` + `preview_owner`, a fixture rig and capture,
  `preview.show_target_rig`, two `mapping.link` rows,
  `area.spaces.active.show_region_ui = True`, then `bpy.ops.screen.screenshot`.
  Measured: `sidebar_width = 280`, `area_width = 1064`. `Region.active_panel_category`
  is **read-only** and no operator selects a sidebar tab, so the `AImation` tab is
  reached with a Win32 click on the tab strip — flaky, and only needed for the
  screenshot, never for the fix.
  (b) **The fix is a ban, not a shape.** Both `ui_units_x` lines are gone; the
  columns are `layout.split(factor=...)` fractions of the width the region actually
  has (`0.37` / `0.59`, the mode column sized to its longest word plus button
  padding); headers shortened to `Control` / `Bone` / `Mode`; the table lost its
  nested box (~12 px of padding the names needed) and reads as a plain section like
  "Capture folder"; the link list is `rows=2, maxrows=6` so it grows with its rows
  instead of reserving empty slots; `Add`/`Remove` moved under the list so the three
  name/mode columns own the width. The new
  `tests/test_blender_addon_layout.py` parses every add-on module and fails on any
  `ui_units_x`/`ui_units_y` assignment — RED observed by re-inserting the line
  (reported `ui.py sets [(123, 'ui_units_x')]`), then restored byte-identical.
  (c) **The mode column is a cell like the other two.** `AIMATION_OT_edit_mapping`
  gained `field="MODE"` (`edit_choices` returns the three modes, `apply_edit` sets
  `item.mode`), so the cell draws a text button instead of an enum dropdown: the
  dropdown's arrow cost ~20 px the 280 px sidebar does not have, and it truncated
  `Rotation`. Measured with `blf.dimensions` at 11 pt: `Rotation` 45 px,
  `Position` 44, `Full` 20, `CaptureFoot` 67, `CaptureHand` 70 — two 70 px names
  plus a dropdown do not fit 280 px, so the mode keeps a plain word and the names
  share the rest.
  (d) **Popup verified in the GUI, deterministically.** `bpy.ops.aimation.edit_mapping
  ("INVOKE_DEFAULT", field="MODE", index=0)` from a timer opened the search popup
  with its three rows (`Rotation` highlighted, then `Position`, `Full`) and
  `_EDIT_CHOICES` read `{'MODE:ROTATION': 'Rotation', 'MODE:POSITION': 'Position',
  'MODE:FULL': 'Full'}` — the empty-popup defect L18 recorded does not reappear for
  the new field.
  (e) **Evidence:** Blender smoke **182 -> 185 checks green** (mode choices, mode
  editing, mode editing refusal, and the row drawing three operator cells with no
  `prop` widget), `ruff check .` clean, full pytest **exit 0**, layout guard green;
  installed-GUI screenshots at the real 280 px show `Foot_CTRL | CaptureFoot |
  Rotation` … `CaptureSpine | Full` with the headers on the same row and no empty
  slots.
  (f) **Risk: none.** The unit touches drawing and one operator's field enum; it
  changes no stored property, no file format and no contract another consumer reads.
  **Landed as `6d7a7fb`** (7 files, 236 insertions, 42 deletions). Native assess
  over `fc6581b..6d7a7fb` returned `risk: medium`, `changed_paths: 8`,
  `changed_lines: 1158`, `review_due: false`, `review_due_reason: under_budget`, so
  that boundary stays open with this commit pending in it and no review was started.
  (g) **Confirmed by the animator in the real sidebar** after restarting Blender:
  *"se ve correctamente en sidebar"*. The layout defect of L33 is closed. T3 stays
  `in progress` only for the interactive retest of the L32 gestures and the row
  editing (direct Ctrl-click mapping, the three table cells, `Add`/`Remove`), plus
  the older pendings for L20's popup, L21's rig in the viewer and the Transpose
  button itself.

L34 (2026-12-01, user request verbatim: *"vamos a hacer un cambio. La ventana que
  abre para isolar el esqueleto no esta teniendo uso, es algo que realmente no
  aporta a nivel de usuario, vamos eliminar esta, no es necesaria."*) — **the
  isolated viewer window is removed; the capture is drawn in the animator's own
  viewport, and only while mapping.** Asked what the capture should do instead,
  the user chose: pressing `Map bones` shows it in their viewport, in bind pose,
  next to the rig; `Esc` / Finish makes it disappear and leaves the scene clean,
  with no extra object saved.
  (a) **What replaced the window.** `preview.show_capture` links the armature
  *in addition* into the animator's scene (guarded by `armature.name not in
  scene.objects`) and sets `pose_position = "REST"`; `hide_capture` unlinks only
  that link, returns the capture to `POSE`, and records the owning scene **by
  name**, so an object the animator owns is never removed and a file saved
  mid-session cannot raise on the next repaint. The rig never moves: it already
  lives in their scene, so `hold_target_rig`/`release_target_rig` only save and
  restore its `pose_position`, replacing `show_target_rig`/`hide_target_rig`/
  `TARGET_COLLECTION`/`_reveal_layer` and the viewport framing. The capture's own
  scene stays as a **headless evaluation surface** — the bake needs a scene it
  can `frame_set` without dragging the rig's action into the evaluation — so
  `PREVIEW_SCENE` became `CAPTURE_SCENE` and `preview_scene()` became
  `capture_scene()`, while the module name stayed.
  (b) **What was deleted.** `open_window`, `viewer_window`, `_shares_layout`,
  `_configure_viewports`, `frame_viewer`, `_frame_objects`, `_extent_points`,
  `_MIN_VIEW_DISTANCE`, `AIMATION_OT_open_viewer` and the panel's "3D viewer"
  box; the session clock (`preview_frame`, `preview_rest`, `preview_owner`, their
  RNA callbacks, `props.owner_of`, `_on_preview_scene_frame` and its
  `frame_change_pre` registration); `props.tool_scene` collapsed to
  `getattr(context, "scene", None)`. `tag_viewer_redraw` became `tag_redraw` and
  tags the `VIEW_3D` areas of every window.
  (c) **The hover overlay followed the pointer, not a window.** `_ray` now
  returns `(origin, direction, region)`, `_HOVER["region"]` stores
  `region.as_pointer()`, and `_hover_region` compares that number instead of
  `viewer_window()`. Measured on 5.2.3: inside a draw handler the context region
  differs from draw to draw, so the number is the only stable identity.
  (d) **The modal's refusal inverted.** `_refusal` used to demand the viewer
  window; it now returns `None` only when `window.scene is props.tool_scene(context)`,
  and otherwise names *"Start mapping from a 3D viewport of this scene"*.
  (e) **A real defect the rewrite exposed.** `transpose.bake` read
  `rest_was = owner.preview_rest`/`source.data.pose_position` **after**
  `mapping.finish`/`hide_capture` had already returned the capture to `POSE`, so
  its "restore the mode" branch had been a no-op since it was written. The smoke
  caught it in the first run (`REST -> POSE`); `_restore` and the `"clock"`
  snapshot entry are gone and the bake now simply leaves the capture in the mode
  sampling requires, pinned by a check.
  (f) **Evidence.** Smoke 185 -> 184 checks and green; full `pytest` green;
  `ruff check .` clean; committed as `14d7b11` (`assess`: `medium` /
  `under_budget`, so no review was due and none was started). New `tests/test_blender_addon_window.py` (no Blender
  needed) bans any viewer name and any `<x>.window.<prop> = ...` assignment
  across the package, because the two facts that make a window costly both live
  on a real screen: `Window.width`/`height`/`x`/`y` are read-only, and a second
  window cannot have a private layout.
  (g) **Pending.** The animator's interactive confirmation after restarting
  Blender: map a few controls in their own viewport and confirm the capture
  disappears on finish.

L35 (2026-12-01, user report verbatim: *"no me permite seleecionar los controles
  de rig al hacer mapping, cuando seleccion el hueso del esqueleto importado y
  pulsar control no selecciona el control del rig."*) — **a Ctrl-click that links
  nothing now says why; the message was the defect.**
  (a) **What the screen said.** The panel read
  *"L_Hand: Ctrl-click a visible rig control"* and *"1820 targets available"*.
  That first sentence was printed for **every** failure of the gesture: no
  control visible at all, a pointer outside the 3D view, a pointer nowhere near
  a control, and a deform bone under the pointer. It names none of the four
  causes, so a report built on it cannot be acted on — which is exactly what
  happened here.
  (b) **The rig, measured.** The `1820 targets` matches `RIG-rain`
  (`D:\RIGS\BLENDER\rain_v2.4\rain_rig.blend`) exactly: a CloudRig with **2215
  pose bones**, 395 deform and **1820 non-deform** — the control count the panel
  offers. With the file's saved bone-collection visibility only **24** bones are
  effectively visible, 59 collections exist and **35 are hidden**, and all 24
  visible bones are controls (`ROOT`, `MSTR-*`, `FK-Chest`, `IK-Pole-*`,
  `ROLL-Foot_Control.*`, …). `IK-Hand.L` is hidden by its collections (`Layer 17`
  and `Body: Main IK Controls` are both off); `FK-Hand.L` sits in the visible
  `Layer 2` but its **pose bone** is hidden. Both gates are real: `_visible_bones`
  skips `pose_bone.hide` outside Edit Mode and requires one collection with
  `is_visible_effectively`.
  (c) **The pick itself is sound, so it was never the suspect again.** A probe
  aimed a perpendicular ray at every visible control's midpoint and the pick
  resolved them (the misses it printed were *other* bones winning, never `None`
  for the whole rig); the pick radius on this rig is **18 cm** (visible extent
  1.83 m, `_PICK_SHARE` 0.10). Driving the real `_mapping_click(..., ctrl=True)`
  against the RocketGirl rig created `Hips -> Rig_RocketGirl: foot_ik.L` with
  `pending` cleared. A `None` therefore means the aimed bone is outside the
  candidate set or the ray is somewhere else — two questions the panel could not
  distinguish, and now can.
  (d) **What changed.** `picking.nearest_segment` (pure, no `bpy`) returns the
  closest bone *however far* it is; `_pick_threshold` became the single
  definition of the radius, used by both `_pick_hit` and the new
  `_miss_reason`; `_miss_reason` reports "no control of `<rig>` is visible (N
  hidden by its bone collections)", "the pointer is not over a 3D view of this
  window", "`<bone>` is a deform bone: Ctrl-click needs a rig control", or "no
  control under the pointer (nearest is `<bone>` at N cm, radius M cm)". The
  normal-click miss stopped answering with the link instruction and now says
  whether a bone was even armed. All of it is measured in the rig's own space,
  exactly as the pick does, so the cm figure is the number the pick compared.
  (e) **Evidence.** The new smoke block drives the **real** `_bone_under` ->
  `_pick` -> `picking` chain against the fixture armature with a world
  translation, which the previous block never did: it stubbed `_bone_under`, so
  the geometry was untested. RED first, against the previous `mapping.py`
  (`git stash`): both message checks fail with
  *"L_Ankle: Ctrl-click a visible rig control"* — the animator's own sentence,
  for two different causes. GREEN after: link resolved through the real pick, the
  miss named with its cm and radius, the deform bone named as such. Smoke 184 ->
  187 checks, full `pytest` green, `ruff check .` clean. Fixture note for whoever
  edits it: `hand_ik` and `hand` are **collinear**, so an axial ray ties at
  distance zero and the winner is iteration order — the block aims
  perpendicularly on purpose.
  (f) **Closed, and the cause stays unnamed — say so.** After the install sync
  and a Blender restart the animator reported the gesture working (*"perfecto, ya
  funciona correctamente"*). The four-way message is a *diagnosability* fix, not
  a pick fix, so the success is most plausibly the synced build finally being the
  one that ran: the earlier session was still on the previous install. Nothing
  observed here identified the original `None`, and no probe ever reproduced one
  from a ray aimed at a visible control, so this is recorded as unexplained
  rather than as a fix that landed.
  (g) **What the probes ruled out, kept so nobody re-litigates it.** Proved on a
  real screen against `RIG-rain`: the ray is exact (an aimed bone projects to a
  pixel, `_ray` from that pixel measures **0.0000 m** to it, `_region_local`
  matches `location_3d_to_region_2d` to the centimetre, `_bone_under` returns
  that bone); the overlay paints (`_track_hover` → `'RIG-rain: FK-Toe.L'`,
  `region_type='WINDOW'`, the region gate matches, `blf` draws, no exception);
  and `_mapping_click(ctrl=True)` links against a real rig. Two things measured
  are worth keeping: `bpy.ops.view3d.select` is **not** an oracle for this —
  it picks by screen distance (~75 px) ignoring depth, so at `ROOT`'s own
  projected midpoint it selected `MSTR-Foot_Parent.R`; and **12 of the 24
  visible controls draw a widget reaching past the 18.3 cm pick radius**, because
  the pick measures the ray against the bone's head-tail segment while an
  animator clicks the drawn shape (`dims` are ~1 m meshes scaled per bone; the
  object matrix is identity, so it does not change the figure). That is a real
  remaining limitation: aim at the stub, not at the rim of a big widget. Also
  measured: `bpy.ops.screen.screenshot` and `screen_full_area` inside a
  `bpy.app.timers` callback hang Blender 5.2.3 headful.
  (h) **One defect found en route and left open.** `_track_hover` computes
  `changed = ... or region is not _HOVER["region"]`, but the stored value is
  `region.as_pointer()` — an `int`, never the `Region` object — so `changed` is
  always true and the modal asks for a full viewport redraw on every mousemove
  while mapping. Harmless on a small rig, wasteful on a 2215-bone CloudRig.

- **L36. The return bake landed; the export half of FR-RET-08 is a decision, not
  a task** (2026-12-01). The add-on half is built and green. The `.fbx` half
  cannot be built on the two obvious routes, and both were measured rather than
  assumed — so it is reported as an open decision instead of an improvised path.
  (a) **What was built.** `blender_addon/aimation_transpose/returnbake.py`:
  `problem(owner)` names every refusal (no scene, no capture, no rig, not an
  armature, nothing mapped, a capture bone the skeleton does not carry, a rig
  control the armature does not carry, axis-angle on the bone being written, a
  rig with no keys, zero resolved links), and `bake(owner)` runs the link table
  backwards — `S = T_pose · O⁻¹` over `transpose.links`, the same rows, the same
  `convert` and the same constant `O` the forward bake used. It writes the
  armature the capture was imported into, only at the frames the **rig** keys,
  forces `CONSTANT`, restores the animator's playhead and the rig's
  `pose_position`, rolls back action + pose + half-built action on any failure,
  and ends by linking the baked skeleton into the animator's own viewport
  (`preview.show_result`) so the result is not invisible. The forward bake's
  internals became shared and public instead of copied: `transpose.links`,
  `depth`, `snapshot`, `prune`, `rollback`, `key_channels`, `to_rigid`,
  `to_matrix`, `Link`; `preview._make_stepped` -> `preview.make_stepped`; new
  `preview.show_result`. New operator `aimation.return_bake` plus a `Return`
  button beside `Transpose`, each disabled by its own refusal (the second refusal
  line is only spent when it differs, because the sidebar has 280 px).
  (b) **RED/GREEN.** The smoke block was written before the wiring and failed on
  exactly one check — `the return bake operator is registered` (`SMOKE FAILED (1
  failure(s))`) — because the module was neither in `_MODULES` nor in the panel.
  Adding both turned it green: smoke 187 -> 212 checks, full pytest 567 green,
  `ruff check .` clean. Note honestly that the *pure* inverse round trip needed no
  new case: `retarget.restore` and its round-trip tests already existed (T4), so
  what S8 adds is the matrix plumbing around them, which only Blender can prove.
  (c) **Measured: Blender's exporter cannot keep sparse stepped keys.**
  `bpy.ops.export_scene.fbx` with `bake_anim=False` (and
  `bake_anim_use_all_actions=False`) writes **0** `AnimationCurve` nodes —
  reproduced three ways: an armature with three keys, a plain object's location
  action, and a re-export of the real capture `jace_prores_6s.fbx` (authored
  `[6,17,31,47,59,71,78,86,100]` -> 0 curves). With baking on it writes one key
  per frame (`234` curves, frames `0-75`, for a 9-key capture), and at its default
  `bake_anim_simplify_factor=1.0` it invents keys: authored `[1,5,9]` came back as
  frames `0,3,4,7,8`. `KeyAttrFlags = 24836` (CONSTANT) **does** survive, so only
  the key *times* are destroyed — which is the whole tool.
  (d) **Measured: the add-on's armature cannot produce a bridge payload.** The
  same file imported with the add-on's `automatic_bone_orientation=True` and with
  the read bridge's defaults has identical bone names and hierarchy (25 bones,
  `Main` root) and identical `rest_q` for `Main`/`Pelvis`, but `L_Hip`'s rest
  rotation is `[1,0,0,0]` against `[0,1,0,0]`; through `state_from_payload` the
  domain deltas reach `worst_t = 79.7156` cm and `worst_q = 1.1349`
  (`jace_prores_6s.fbx`). `state_from_payload` ignores `rest_q`, but `t` and `q`
  differ, so a payload built from the add-on's armature would write a broken
  skeleton into the application.
  (e) **What the export needs, for whoever decides.** Three shapes remain, and
  none of them is an implementation detail: (1) a *dedicated export bridge* the
  add-on ships itself, emitting the application's payload format in the
  **bridge's** convention, which means measuring and inverting the
  `automatic_bone_orientation` difference per bone; (2) the add-on writing FBX
  directly through the application's own pure-Python writer
  (`adapters/io/fbx/binary.py` + `document.py`, no third-party imports, so it can
  run inside Blender) — but only after the domain state is expressible in the
  bridge's basis, which is the same measurement as (1); (3) the animator exports
  the production skeleton from Blender and the application re-imports it,
  accepting that Blender's exporter bakes — which contradicts FR-EXP-02's sparse
  stepped contract, so it is not really an option. The application's writer stays
  the only writer that satisfies the conventions — FR-RET-08's own wording — and
  the add-on must not become a second one.
  (f) **Honest limits of what was built.** The return bake writes rig-edited
  values only for channels the mapped links own; unowned channels, including
  unmapped capture bones, are carried forward from the capture's existing
  action. A partial mapping therefore combines the rig's edited mapped channels
  with the original capture animation elsewhere. It samples only the rig's keyed
  frames and returns them stepped, so a rig refined with smooth curves between its
  keys comes back as the poses *at* its keys: that is the tool's contract (golden
  poses, FR-EXP-02), not a loss to be fixed later. And a capture swapped under a
  live mapping keeps its links by name (S7), which is why the refusal for a bone
  the new skeleton does not carry had to be named.

L37 (2026-12-01, user report verbatim: *"ok, veo el botón return, la animación
  difiere un poco de la del rig, sobre todo en piernas y tronco"*) - **the return
  bake now preserves the capture's original animation outside the channels
  actually edited by mapped links, and its inverse transform is evaluated in the
  correct space.**
  (a) **Reproduced before fixing.** The first real-capture probe compared only
  rotation fcurves and reported an exact round trip, so it could not detect
  translation drift. The second probe compared every action channel and
  armature-space bone pose on `jace_prores_6s.fbx`: the return action had 25
  channels instead of the capture's 75; it had dropped `Main.location`,
  `Pelvis.location`, and every channel of the unmapped bones. With a hostile rig
  transform, every returned bone was about 15,913 cm from its captured pose.
  The new RED smoke uses non-zero root/pelvis translations and an unmapped
  `L_Toe`; three S8 checks failed: unowned channels were absent, action values
  differed, and the root's captured rotation was lost. Two fixture-count checks
  also needed to derive their expected count from the generated FBX files.
  (b) **Two independent root causes.** The inverse was applied in the wrong
  order: `O` is expressed in rig armature space, so the valid return is
  `convert⁻¹ · (T_pose · O⁻¹)`, not
  `(convert⁻¹ · T_pose) · O⁻¹`. Separately, detaching the capture's action to
  build the return action discarded every curve whose path the links did not
  key. A rotation-only link has no rig-side translation to read, and an unmapped
  bone has no rig control at all; neither means that the capture's old channels
  should be erased.
  (c) **GREEN.** `_place` now subtracts `O` before converting into capture space.
  `transpose.channel_paths` defines the mode-owned paths once, shared by
  `key_channels` and the return bake; `_carry` copies every previous action curve
  outside those paths into the new action before all keys are made `CONSTANT`.
  The smoke checks full channel-path coverage and value equality for an unedited
  round trip with real root/pelvis translations and an unmapped bone. Blender
  smoke passes **214 checks** and `ruff check .` is clean. The first post-fix
  full pytest run exited 0; a later closure run had **566 passed, 1 failed** on
  the known load-sensitive `test_a_timed_out_worker_is_terminated_not_orphaned`,
  which passed when rerun alone (**1 passed**). On the real capture, the probe
  now finds 75 channels and a maximum
  evaluated armature-space positional delta of **0.0028 cm** per bone (down from
  approximately **15,913 cm**); rotation deltas remain 0. A remaining 0.0023
  component difference in `Main.location` is Blender's keyed float precision.
  Risk: none - the output-action regression is pinned by the real Blender smoke,
  pure retarget behavior remains pinned, and the previous action is retained for
  rollback.
  The installed add-on was synchronized at
  `%APPDATA%\Blender Foundation\Blender\5.2\extensions\user_default\aimation_transpose`;
  both files match SHA-256 source-to-install (`returnbake.py`:
  `412F79EBCBB6C4738E9CAA261E929D35E3E16EA59CBAFCC580F580F053EC7389`,
  `transpose.py`:
  `EAE5A76F43A6B31DBB14D3A19753E1379AF632CAE3B5F27325D2E078DA6EC583`) and no
  installed `__pycache__` remains. The animator must restart Blender to load it.
  (d) **Checkpoint.** The correction landed as `b54ad80` on
  `feat/blender-transpose`. Receipt-driven development is on; assessment over
  `f0c6768..b54ad80` returned `medium`, `review_due: false`,
  `review_due_reason: under_budget`, so no native review was started.

L38 (2026-12-01, user request verbatim: *"termina la exportación"*; selected
answer verbatim: *"FBX desde Blender (Recommended)"*) — **export the refined
animation directly from Blender as an application-compatible sparse FBX.**
Decision: the add-on exposes `Export FBX`, uses the same pure-Python writer
implementation as the application, and converts the returned poses into the
read bridge's armature convention before writing. Do not use Blender's exporter
or introduce a separate JSON hand-off step; both would violate the selected
workflow or the sparse-key contract. Route: inline, one export behavior with no
parallel Writer trigger. The 30 fps smoke round-trip passes through the
application bridge with names, hierarchy, `Main`, exact sparse keys, FPS and
domain poses. Risk: item 5 — the new extension-staging path controls which
executable writer/bridge modules Blender receives.

L39 (2026-12-01, user instruction verbatim: *"perfecto, guarda hasta este punto,
commit y continuaremos en siguiente sesión"*) — **checkpoint the direct exporter
as partial; the fractional-rate blocker is not fixed in this session.**
  (a) **Verified at the common rate.** Blender smoke passes **227 checks**;
  the exported FBX re-imports through the app bridge with exact keys, FPS,
  hierarchy, rest offsets, `Main`, and domain poses at 30 fps. The extension
  staging tests pass; the staged Blender extension builds to ZIP with all 13
  shared writer/bridge modules; `ruff check .` is clean. The final pytest run
  had **572 passed, 1 failed** on the known load-sensitive
  `test_a_timed_out_worker_is_terminated_not_orphaned`, which passed in an
  isolated rerun. The installed extension has 27 staged files with matching
  SHA-256 hashes; no `__pycache__` remains.
  (b) **Independent verifier result.** S8 remains unmet at fractional rates: at
  23.976 fps the export state reads 24.0; at 27.5 fps, frames `(2, 9, 23)`
  re-import with up to 0.105775 cm translation and 0.008855 quaternion-component
  drift. The verifier reproduced the pose drift through the baseline writer and
  bridge too. Its other finding — the obsolete statement that the export
  decision was open — is corrected in `spec.md`. The targeted correction/recheck
  was not run because the user asked to stop at this checkpoint.
  (c) **Diagnosis for next session.** The app writer selects standard `TimeMode`
  using `int(round(fps))`; 23.976 is therefore labelled as 24 despite its
  `CustomFrameRate`. The bridge reports Blender's rounded scene rate and rounds
  F-curve positions before sampling at integer frames. A temporary RED test
  confirmed 23.976 currently emits TimeMode 11 rather than custom mode 0 (3
  other cases passed); it was removed from the checkpoint. Next: use custom
  TimeMode for non-standard FPS, read exact `CustomFrameRate` in the bridge, map
  imported subframe key positions back to integer source frames, sample at
  those subframes, and add 23.976/27.5 regression cases. Also add the verifier's
  remaining package-bytecode, non-empty-destination, and overwrite-preservation
  probes, then perform a targeted recheck of these S8 blockers.
  (d) **Risk: item 5** — the extension stager packages executable writer/bridge
  modules. Checkpoint commit: `265158b` on `feat/blender-transpose`, not pushed.
  Receipt-driven development is on; assessment over
  `f0c6768..265158b` returned `risk: high`, `review_due: true`,
  `review_due_reason: high_risk`. Native STATUS/consent was not started because
  the user explicitly asked to continue in the next session. After the
  fractional-rate correction, reassess the new candidate, then follow its
  provider-issued review transition and consent. The add-on is installed, but
  Blender should not be restarted for the fractional-rate acceptance test until
  that correction is made.

L40 (2026-12-01, user instruction verbatim: *"vamos con la corrección de
subframe primero"*) — **the fractional-rate blocker is corrected and pinned by
tests.**
  (a) **Measured cause (Blender 5.2.3).** The FBX importer converts authored
  times back to frames with the *integer* `render.fps` and stores the scale in
  `fps_base`: a 27.5 fps capture imports with `fps=28`,
  `fps_base=1.0181818` and puts authored frames 2/9/23 on
  2.036364/9.163636/23.418182. Because the capture action is stepped, sampling
  integer frame 9 returns the *previous* key's pose — measured in the smoke as
  `w=0.99619` (the 10° key) where the 45° key belongs. A 23.976 capture written
  with `TimeMode` 24 is worse: the importer reads 24.0 fps and every key scales
  by 24/23.976.
  (b) **Writer (`fbx/document.py`).** `_time_mode_for_fps` claims a standard
  `TimeMode` only for an exact standard rate, so 23.976 now writes mode 0 with
  `CustomFrameRate=23.976`. RED: `test_a_near_match_rate_writes_custom_time_mode
  [23.976-0]` observed 11 while the other three cases passed; green after.
  (c) **Bridge (`fbx/blender_import.py`).** `_keyed_positions` keeps the exact
  keyed positions, `_source_frame` divides `fps_base` back out to recover the
  authored frame, and `scene.frame_set(floor, subframe=…)` samples the authored
  instant instead of a rounded neighbour. The reported rate is rounded to six
  decimals so the float32 `fps_base` noise (27.5000004) never reaches
  `CustomFrameRate`.
  (d) **Add-on (`preview.py`).** `_import` returns the importer's `fps_base`;
  `rescale_keys` divides every key (and its handles) by it and snaps to the
  authored integer; `_publish` sets `fps_base = render.fps / capture_fps` so the
  capture's private scene plays at the authored rate and `capture_fps` is
  rounded to six decimals. RED: with `rescale_keys` disabled the smoke reported
  positions `[2.036364, 9.163636, 23.418182]` and the previous-key poses.
  (e) **Evidence at L40.** The initial Blender smoke reached 245 green checks,
  including the 27.5 fps full fractional-export round trip; the independent
  verifier's follow-up and the 23.976 add-on path are recorded in L41.
  `tests/test_fbx_document.py` initially gained four parameterized cases;
  `tests/test_blender_addon_package.py` gained the bytecode-staging regression.
  The 30 fps round trip is unchanged.
  (f) **Risk: item 1 and item 3** — the written FBX now differs for a
  near-match rate (`TimeMode`/`CustomFrameRate`), and that file is the contract
  Maya/Blender read.

L41 (2026-12-07, user instruction verbatim: *"continua"*) — **S8's targeted
fractional-rate verification is green; the final interactive check remains.**
  (a) The independent verifier compared baseline `265158b` with `1b6e79d` and
  marked B1-B4 met: exact/custom `TimeMode`, 27.5/23.976 bridge frames and poses,
  bytecode-free staging, and named/atomic `Export FBX` destination failures.
  The verifier ran Ruff, pytest (578 passed), and the Blender headless smoke
  against its isolated HEAD copy; all passed. It also supplied regression
  probes for additional near-standard rates and export failure destinations.
  (b) Integrated those probes: the writer test now covers exact standard rates
  plus 23.98/29.97/59.94 custom modes; the package staging test covers nested
  and uppercase bytecode; and the Blender smoke covers directory, wrong-suffix,
  and empty destinations. The add-on import/bake/return/export/re-import path
  now runs at both 27.5 and 23.976 fps. Its rate tolerance is 1e-5, above the
  documented six-decimal plus float32 reporting noise. The bytecode filter is
  case-insensitive.
  (c) Final local verification: Blender 5.2.3 smoke **258 checks green**;
  pytest **584 passed** (one load-sensitive timeout test failed once under
  concurrent load, then passed isolated and the full suite passed on rerun);
  `ruff check .` clean. Re-staged and installed the extension: 27/27 files
  match by SHA-256, no extra files or `__pycache__`.
  (d) A new native-review attempt on the prior candidate stopped at
  `unachievable_lens_slot`: the reviewer child returned `provider_failed`, and
  OpenCode's dispatch reservation cannot be released. The exact selectorless
  preflight still offered that same consumed lineage, so no further lifecycle
  operation was run. This is not a completion receipt. The follow-up candidate
  needs its own assessment and, if due, a fresh consent/review lifecycle.
  (e) **Risk: item 5** — the case-insensitive extension staging filter changes
  which generated bytecode can enter the installed package. The animator must
  restart Blender and perform the interactive `Export FBX` check; no push, PR,
  or merge was performed.

L42 (2026-12-07) — **the follow-up's packaging and fractional-path checks are
independently green.**
  (a) Against baseline `1b6e79d`, the bytecode regression was RED because
  `UPPER.PYC` reached the staged extension, and GREEN on the candidate. The
  targeted package test passed; `ruff check .` passed; Blender 5.2.3 smoke
  passed with both 27.5 and 23.976 fps paths. No full pytest was run by this
  verifier; the parent's 584-test full run and targeted package-test spot-check
  passed.
  (b) Verdicts: S2, S3, S5, S6 and S9 met; the headless portions of S8 met.
  S1, S4 and S7 remain unverified only for their documented interactive GUI
  acceptance. The interactive `Export FBX` acceptance also remains pending.
  Scratch `C:\Users\josea\AppData\Local\Temp\opencode\verify-fractional-followup-1`
  was removed by the parent.

L43 (2026-12-22, user instruction verbatim: *"el export de fbx vamos a
anularlo, tenemos el exportador de blender y usaremos esa opcion que ya esta
hecha y funciona."*; after the evidence the user replied verbatim:
*"Entiendo y tienes razón, seguimos con el plan"*) — **the FBX export stays;
the native review of the follow-up candidate is blocked by the host's review
transport.**
  (a) **Proposal and evidence.** The animator proposed cancelling the add-on's
  `Export FBX` and using Blender's own exporter. The repo's measured facts
  (L36 c, AGENTS.md) say `bpy.ops.export_scene.fbx` with `bake_anim=False`
  writes 0 `AnimationCurve` nodes, baking writes one key per frame and the
  default simplify factor invents keys; the app's refined-FBX import would
  receive a dense timeline instead of the golden poses. The animator accepted
  and the existing plan stands.
  (b) **Native review, full candidate.** RDD is on (`gentle-ai review mode
  status`: on, decided by global). Assessment over `f0c6768..5064d3a`
  (`--committed-only`) returned `risk: high` (`process_boundary` on
  `blender_addon/aimation_transpose/export.py`), `review_due: true`, 23 paths /
  4201 changed lines. The preflight (`--lenses=risk,resilience,reliability`)
  returned a START; executing it returned `lens_context_budget_exceeded` in
  preflight — the candidate's reviewer evidence exceeds the native context
  budget, `mutation_outcome: not_started`, no authority created. The tool
  directs splitting into smaller candidates.
  (c) **Native review, reduced candidate.** Assessed the last commit `5064d3a`
  (`--base-ref=HEAD~1 --committed-only`, 6 files / 192 lines): preflight
  returned its own START with a `gentle-ai.review-integration.consent/v3`
  envelope (risk `medium`, lenses `review-risk,review-reliability`). The
  animator chose *granted*; START created lineage `review-b02c6de869cdc9c6`
  (state `reviewing`, revision `sha256:a516d276...`, correction budget 96). The
  bound STATUS returned the `collect` transition with two reviewer slots
  (`review-risk` order 0, `review-reliability` order 1).
  (d) **Blocker.** Both subagent launches (each `agent` and `prompt` copied
  exactly from its `provider_task`) returned
  `opencode_review_transport_relay_refused (reason: relay_unavailable)` with
  empty content. The bound STATUS re-offered the same two slots; a second
  identical launch pair was refused the same way. No reviewer result exists,
  nothing was submitted to `review.capture-result`, no acknowledgement was
  attempted; the lineage stays `reviewing` and the candidate is not approved.
  This is the same class of host-side failure as the L41(d) attempt.
  (e) **Pending.** The interactive `Export FBX` acceptance (animator, after
  restarting Blender) and a native review whose lens agents can actually be
  dispatched (the host relay is unavailable in this runtime). The pending slice
  remains `f0c6768..5064d3a`; the split candidate is `5064d3a` over base
  `1b6e79d` (base tree `65cb0f48...`). No code changed, nothing committed or
  pushed.

L44 (2026-12-22, user reports verbatim: *"al intentar exportar el fbx me pide
  que defina un archivo de salida, pero no veo donde poder definirlo."* and
  *"no aparece la ventana, solo el mensaje: choose and FBX output path al pie
  del UI aimation"*) - **the Export FBX button never opened its dialog because
  a sibling layout's `operator_context` flipped it to EXEC; fixed in
  `61bbadd`.**
  (a) **Root cause.** `UILayout.operator_context` is shared with the root
  layout, not local to the sub-layout it is set on (Blender 5.2.3). In
  `AIMATION_PT_transpose.draw`, `remove_column.operator_context =
  "EXEC_REGION_WIN"` (`ui.py:251` before the fix) flipped the root layout and
  every later row; a headful probe of the real draw read `PROBE
  export_button_ctx EXEC_REGION_WIN` for the export row. In EXEC context the
  click ran `AIMATION_OT_export_fbx.execute` with an empty `filepath`, so
  `export_fbx` reported `Choose an FBX output path` (`export.py:307`) in the
  panel footer and no file browser ever opened - exactly the animator's report.
  Direct invocations in `INVOKE_DEFAULT` and in the panel's own
  `INVOKE_REGION_WIN` context always opened the file browser, which is why
  every earlier probe missed it. A second probe confirmed setting INVOKE on a
  row immediately before adding its operator restores that operator's context
  (`PROBE export_after INVOKE_REGION_WIN`).
  (b) **Fix.** Removed the `EXEC_REGION_WIN` assignment from `remove_column`
  (`AIMATION_OT_remove_mapping` has only `execute`, so it behaves the same in
  invoke context) and pinned `export_button.operator_context =
  "INVOKE_REGION_WIN"` before adding `aimation.export_fbx`. Landed as
  `61bbadd` (2 files: `ui.py` + new static guard
  `tests/test_blender_addon_operator_context.py`; 115 insertions, 1 deletion).
  (c) **Guard.** The new test bans any `EXEC_REGION_WIN` assignment across the
  add-on modules and requires the export button's layout to set
  `INVOKE_REGION_WIN` before adding its operator. Evaluated through the
  test's own AST predicates against `HEAD`'s `ui.py`, it reports the EXEC
  assignment at line 251 and `pinned=False` (the RED case); after the fix both
  tests pass. Full pytest: 598 collected, all passed (the known load-sensitive
  `test_a_timed_out_worker_is_terminated_not_orphaned` flaked in one full run
  and passed alone and in the rerun); Blender 5.2.3 headless smoke: 258 checks,
  `SMOKE PASSED (0 failure(s))`; `ruff check .` clean.
  (d) **Installed sync.** Re-staged with `blender_addon/package_extension.py`
  into `%APPDATA%\Blender Foundation\Blender\5.2\extensions\user_default\
  aimation_transpose`: 27 files, 0 SHA-256 mismatches, no `__pycache__`. The
  animator's open Blender session still holds the pre-fix `ui.py` in memory
  until restarted.
  (e) **Assessment.** `gentle-ai review assess --base-ref=HEAD~1
  --committed-only` over `61bbadd`: risk `medium` (`executable_change`,
  `ui.py`), 2 paths / 116 changed lines, `review_due: false`,
  `review_due_reason: under_budget` - no native review due for this commit.
  (f) **Native review of `5064d3a` (L43 d) still blocked.** The bound STATUS
  (`review-status4.json`) re-offered the same two reviewer slots; a third
  launch pair was refused identically with
  `opencode_review_transport_relay_refused (reason: relay_unavailable)`. No
  capture submitted, lineage `review-b02c6de869cdc9c6` remains `reviewing`,
  candidate not approved.

L45 (2026-12-22, user confirmation verbatim: *"vale, aparentemente todo
  correcto, exporta correctamente de vuelta con las golden pose en steped"*) -
  **the animator restarted Blender and the interactive `Export FBX` acceptance
  for S8 passed.** After the L44 fix the panel's `Export FBX` opens the file
  browser and writes the refined FBX through the shared pure-Python writer;
  the animator inspected the result and reports the golden poses come back
  stepped. T5's interactive acceptance is closed. The only open item on T5 is
  the native review of `5064d3a` (lineage `review-b02c6de869cdc9c6`), still
  waiting on the host's review transport relay (`relay_unavailable`, L43 d /
  L44 f). No code changed; nothing pushed.

L46 (2026-12-22, user instruction verbatim: *"cierra T5"*) - **T5 closed on the
  animator's instruction.** All functional acceptance for S8 is met and
  recorded (L36-L41, L44, L45). The native review of `5064d3a` (lineage
  `review-b02c6de869cdc9c6`) stays unapproved: the host's review transport
  relay refused every reviewer launch (`relay_unavailable`, L43 d / L44 f), and
  the animator chose to close T5 without it. The lineage remains `reviewing`;
  no acknowledgement was issued and no review authority was burned. The
  branch's unpushed commits stay local; push/PR remain the user's decision.
