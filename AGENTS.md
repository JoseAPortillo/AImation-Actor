# AImation Actor — Agent Guide

AImation Actor is a standalone desktop tool for professional 3D animators. It
extracts **Golden Poses** (key poses) from a reference video frame by frame,
imports/exports `.fbx` with **sparse (stepped) keyframes**, and fills the empty
gaps with a 3D motion diffusion model (**CondMDI**).

- **Python 3.14+**, PySide6 desktop application. The pose engine runs in its own
  Python 3.10 environment, outside this process (see «Pose engine decision»).
- Target: Windows production workstations with **≤ 10 GB VRAM**.
- **Source of truth:** `docs/Plan_AImation_Actor_EN.md` is the full functional
  spec. `spec.md` holds the implementable, ID-tagged requirements (SDD layer).
  This file is the quick summary for agents. Where they disagree, the plan
  wins — **except** for the FBX backend and pose engine decisions below.
  The plan keeps its original wording but now carries a **superseded-statements
  notice at the top** plus an inline marker on every affected sentence, so a
  reader who lands mid-document still sees that those two technologies were
  replaced. Never implement a technology the notice lists as superseded.

## Architecture: Hexagonal Monolith (Ports & Adapters)

External dependencies (PySide6, PyTorch, Blender) must never leak into the
animation core.

- **Dependency direction is one-way:** `adapters → ports → core`. Never import
  adapters from `core` or `ports`.
- `core/` — pure domain logic. **Zero external dependencies** (no Qt, no torch,
  no Blender).
- `ports/` — abstract contracts only. No implementations, no third-party imports.
- `adapters/` — all concrete integrations, isolated behind ports.

### Directory structure

```text
aimation_actor/
├── main.py                     # Application entry point
├── core/                       # DOMAIN LAYER — pure logic, 0 external deps
│   ├── models.py               # TimelineState, Keyframe, JointData
│   └── services.py             # key management, offset calculation
├── ports/                      # INTERFACE LAYER — abstract contracts
│   ├── io_port.py              # FBX read/write contract
│   └── ai_port.py              # pose-engine + inbetweening contract
└── adapters/                   # INFRASTRUCTURE LAYER — concrete integrations
    ├── gui/                    # main_window.py, video_player.py, viewport_3d.py
    ├── io/                     # fbx_adapter.py — the IOPort implementation
    │   └── fbx/                # pure-Python FBX writer + Blender read bridge
    └── ai/                     # hmr2_adapter.py, condmdi_adapter.py
tests/                          # unit tests for core and ports
assets/                         # icons, styles, sample data
blender_addon/                  # GPL Blender extension: the retarget tool
└── aimation_transpose/         # capture viewer + control-rig transposition (FR-RET)
    └── tests/                  # headless bpy smoke (needs a Blender install)
```

## Tech stack

| Concern        | Choice                                                        |
| -------------- | ------------------------------------------------------------- |
| Language / GUI | Python 3.14+, PySide6 6.12 (Qt6)                               |
| Video          | `QtMultimedia` / `QtMultimediaWidgets` (streaming)            |
| 3D viewport    | `QOpenGLWidget` + PyOpenGL (or QtQuick3D)                     |
| **3D I/O**     | **Custom pure-Python FBX writer** + **Blender 5.2 for reading** |
| Pose capture   | **HMR2.0** — single-image SMPL regression, out-of-process      |
| AI backend     | PyTorch 2.x (CUDA build)                                      |
| Inbetweening   | CondMDI (MVP; measured: ~1.8 GB VRAM peak, ~64 s for the full 193-sample window on an RTX 3080 10 GB card); MDM / LAFAN1 on roadmap |
| Tooling        | `venv` + pip; Ruff (lint/format); pytest (+ pytest-qt)        |

### FBX backend decision (supersedes the plan)

The plan proposes the Autodesk FBX Python SDK. **This project avoids it entirely**,
splitting the read and write paths:

- **Writing — a custom, pure-Python binary FBX writer** (`adapters/io/fbx/`):
  a node codec (`binary.py`) plus a `TimelineState` → node-tree builder
  (`document.py`). It emits only the subset we need (a `LimbNode` skeleton and
  constant-interpolation curves), so **sparse, stepped keys survive verbatim**.
  Blender's exporter is not used to write: it bakes one key per frame and
  renumbers the frame range, which destroys the tool's core requirement.
- **Reading — Blender 5.2 as an external subprocess**:
  `blender --background --factory-startup --python <bridge> -- IN OUT`
  (`adapters/io/fbx/blender_import.py`) imports the file and dumps the animation
  to JSON. Blender's importer is the most battle-tested, needs no SDK, and the
  subprocess isolates both the GPL and any Blender crash from the Qt app.
  **Do not `import bpy` into the application process.**
- Blender path: `C:\Program Files\Blender Foundation\Blender 5.2\blender.exe`
  (override with the `AIMATION_BLENDER` env var or the adapter's
  `blender_executable` argument).

### FBX conventions (writer ↔ reader)

- **Axes:** the domain is **Z-up** right-handed centimetres; FBX output is
  **Y-up** right-handed centimetres. Translations and rotations are conjugated by
  `A = R_x(-90°)` (see `adapters/io/fbx/transform.py`). Rotations are written as
  **Euler XYZ degrees** (`RotationOrder = XYZ`); stepped keys make this lossless.
- **Time:** `time = frame / fps * KTIME`, i.e. FBX time 0 = frame 0. Blender only
  *appears* off by one because its importer defaults to the 1-based
  `anim_offset = 1.0` — validate with `anim_offset = 0.0`.
- **Read bridge:** emits raw armature-space (FBX-space) local transforms plus the
  armature object's `matrix_world` quaternion and scale; the adapter converts
  them (`t_domain = rotate(q_world, t) * scale * 100`,
  `q_domain = q_world ⊗ q ⊗ q_world⁻¹`). Sampled frames are the union of all
  fcurve keyframe times, each recorded as a full pose snapshot.
- **Precision:** Blender keeps transforms in float32, so a read/write round trip
  is exact only to ~1 ULP of the magnitude (~1.2e-4 at 1000 cm).
- **Stepped tangents do not survive a Blender import.** The writer emits
  `KeyAttrFlags = 24836` (CONSTANT), and the file is genuinely stepped, but
  Blender's importer never reads that field: its own source says *"Currently,
  linear interpolation is assumed, but FBX does store how keyframes should be
  interpolated"* (`import_fbx.py:716`). Anything that imports a capture into
  Blender must re-assert `interpolation = 'CONSTANT'` on the loaded keyframes
  (the add-on does this in `preview._make_stepped`) or it will display
  in-between poses the animator never keyed. Reading keyed frames directly, as
  the read bridge does, is unaffected.
- **Two import conventions, on purpose.** The add-on imports captures through
  the legacy importer (`bpy.ops.import_scene.fbx`) with
  `automatic_bone_orientation=True`, because at its default the importer keeps
  the FBX-authored axes and draws the skeleton inside-out (measured on a
  synthetic capture: the `Pelvis` bone, whose rest offset goes down from the
  hips, spans y 90 → 170 with the flag off and y 90 → 10 with it on). The
  application's read bridge (`adapters/io/fbx/blender_import.py`) keeps the
  importer's defaults: every documented round trip (FR-IMP-01/02, FR-EXP-02) was
  validated against the armature-space basis that convention produces, so
  changing the bridge means re-validating `transform.py`, not just flipping a
  flag. **The return bake lives with this split and cannot undo it.** It writes
  into the production skeleton (`blender_addon/aimation_transpose/returnbake.py`)
  — the armature the capture was imported into, so names, hierarchy and the
  `Main` root survive by construction — and the two paths do not agree on bone
  axes by design. That is why it must never hand the application a bridge
  payload: measured on `jace_prores_6s.fbx`, the same file imported both ways has
  identical bone names and hierarchy and identical `rest_q` for `Main`/`Pelvis`,
  but `L_Hip`'s is `[1,0,0,0]` with the add-on's flag and `[0,1,0,0]` with the
  bridge's defaults, and through `state_from_payload` the domain deltas reach
  `79.7` cm of translation and `1.13` in quaternion terms — a payload from the
  add-on's armature would write a broken skeleton. The return bake also applies
  the rest-offset inverse while still in rig armature space, then converts back:
  `convert⁻¹ · (T_pose · O⁻¹)`. Since it replaces the capture's Action, it
  carries forward every old curve outside the mapped links' owned channels;
  otherwise a rotation-only link or unmapped bone silently loses captured
  translation/animation. Its `Export FBX` operator reads the original capture
  through the application's default-convention bridge, converts each returned
  bone pose by its rest matrices, then calls the same `BlenderFbxAdapter.save`
  implementation. Package the add-on with
  `blender_addon/package_extension.py`; the staged `_shared/aimation_actor`
  modules are byte-for-byte copies of the application's writer and bridge. Do
  not install an unstaged extension source tree when validating export.
- **Blender's exporter cannot write this tool's FBX, measured on 5.2.3.** With
  `bake_anim=False` (and `bake_anim_use_all_actions=False`) the exported file
  contains **0** `AnimationCurve` nodes — reproduced on an armature with three
  keys, on a plain object's location action, and on a re-export of the real
  capture `jace_prores_6s.fbx` (authored `[6,17,31,47,59,71,78,86,100]` → 0
  curves). With baking on it writes one key per frame (234 curves, frames 0-75
  for a 9-key capture), and at its default `bake_anim_simplify_factor=1.0` it
  invents keys (authored `[1,5,9]` → frames 0, 3, 4, 7, 8). `KeyAttrFlags =
  24836` (CONSTANT) *does* survive, so only the key **times** are destroyed. The
  add-on therefore ends at the baked, `CONSTANT` production skeleton; writing the
  file is still the application's own writer's job, and the hand-off between the
  two is an open decision (feature doc L36), not something to improvise.
- **`bpy.ops.wmf.fbx_import` is a name without an operator** in 5.2.3
  (factory-startup): the attribute exists but resolving its RNA raises
  `KeyError: get_rna_type("WMF_OT_fbx_import") not found`. The legacy importer is
  the one that runs, and the only one carrying `automatic_bone_orientation`.
- **Limitation:** `JointData.rest_translation` is a parent-frame `Lcl` offset and
  the domain assumes identity bind rotations. Animation round-trips exactly, but a
  foreign rig with rotated bind orientations has no faithful bind *pose* here.

### Pose engine decision (supersedes the plan)

The plan names **GVHMR** as the capture engine. **This project uses HMR2.0**
(`shubham-goel/4D-Humans`). The plan's premise — FR-CAP-05's *"GVHMR processes
**only** that isolated frame"* — is false as written, and the correction is the
whole reason for the switch: GVHMR is **sequence-native**. Its world trajectory
starts at `[0,0,0]` and accumulates per-frame root velocities, its foot-locking
updates frame by frame, and its camera frame comes from visual odometry. At one
frame — exactly what marking a Golden Pose produces — those mechanisms are
undefined, not merely weakened.

Its own ablation says the temporal machinery serves the **world**, not the
joints: removing foot-locking leaves local `PA-MPJPE`/`MPJPE` unchanged
(`39.5`/`66.0`) while only the world metrics degrade (`WA-MPJPE100` `78.8 →
89.3`). M8 now retains HMR2's best-effort single-image root position relative
to the first captured frame; this does not provide GVHMR's temporal world
trajectory or foot-locking, so GVHMR's advantage remains **unreachable here** —
while costing ViTPose (~2.55 GB), a detector, and a much heavier pipeline.

- **Engine: HMR2.0** — single-image by design, MIT code, ~2.7 GB checkpoint.
  Accuracy on 3DPW `PA-MPJPE`: `44.5 mm` for the `a` variant and `54.3 mm` for
  the **released** `b`. That one column is **not** the deciding one — `b` is the
  authors' pick, beating `a` on Human3.6M `PA-MPJPE` and on **every 2D PCK
  column** (on `LSP-Ext` at `@0.05`, `0.53` against `0.38`), and they describe it
  as the *"more robust model"* for unusual poses. GVHMR's `36.2 mm` is *with 120
  frames of context*, which is not available at one frame. **Budget an animator
  cleanup pass per Golden Pose** — even `b`'s `LSP-Ext` `PCK@0.05` is `0.53`.
- **Out of process, like Blender.** HMR2.0's stack pins versions this project's
  interpreter does not carry, so it runs in its own **Python 3.10** environment
  and the adapter talks to it across a process boundary.
  **Never import the engine into the application process** — same isolation
  reasons as `bpy` (FR-IMP-03).
- **No `detectron2`, but `chumpy` IS required.** `detectron2` only produces
  bounding boxes (the model and its dataset class consume boxes directly) and the
  animator already chooses the frame, so a manual box — or any detector — replaces
  it. `chumpy`, by contrast, is a **runtime** dependency, not a one-off offline
  tool: `convert_pkl()` unpickles the SMPL body model, which contains
  `chumpy.ch.Ch` objects, and re-pickles them unchanged — so `smplx` must be able
  to import `chumpy` at *load* time too. Install the git fork 4D-Humans pins;
  PyPI `0.70` builds but **cannot import** under numpy 2 (`chumpy/__init__.py`
  does `from numpy import ... int ...`, and `np.int` was removed in numpy 1.24).
- **Weights are user-supplied, never vendored.** The checkpoint and the SMPL body
  model are downloaded and registered by the user; no weight file is tracked.
- **Licensing — do not lose this.** The *code* is MIT, but the runtime needs
  `smplx` and the **SMPL body model**, both **non-commercial-only and
  non-redistributable**. Personal use is covered. **Distributing or selling this
  tool requires a commercial licence from Meshcapade/Max-Planck** — and no
  permissively-licensed body-model estimator exists (HybrIK, OSX, SMPLer-X,
  TokenHMR, Multi-HMR and VideoPose3D all inherit the same terms). Only landmark
  models such as MediaPipe BlazePose (Apache-2.0) avoid it, and they ship no body
  model and publish no 3D accuracy metric at all. See `spec.md` §4.14.
- **Open, not yet measured:** the absolute **hip height** comes from a
  weak-perspective estimate, so monocular scale is a learned guess rather than a
  measurement; and no VRAM/latency figure is published for HMR2.0. Both are
  measured before the adapter is specified in detail (`spec.md` §4.13).

- **2D overlay refinement — engine-only.** The HMR2 worker optionally runs
  torchvision COCO Keypoint R-CNN for visible limb landmarks and MediaPipe
  Tasks `PoseLandmarker` for hand/foot landmarks (`foot_index`, `heel`,
  `index`, `pinky`). These dependencies and the `pose_landmarker_full.task`
  asset stay in the Python 3.10 engine environment; the Qt application never
  imports `cv2`, `torch`, or MediaPipe. If either model is unavailable or its
  landmarks are below confidence, the worker preserves the HMR2 projection.

## Domain invariants (do not break)

- **SMPL → production hierarchy** is remapped under a ground root bone `Main`.
- **`Main` is the animator's world control.** M8 captures best-effort root
  displacement on X/Y/Z relative to the first captured frame, keeps `Main`
  rotation identity, and exports its stepped translation. Moving `Main` never
  rewrites the captured local coordinates of its children, so world placement
  stays independent from the captured pose.
- **Pelvis** stores residual local height after root displacement: local X/Y =
  0, while its Z offset plus `Main` Z reconstructs the captured hip height.
- **Pose translations are offsets from each joint's `rest_translation`**, not
  absolute locals: the FBX writer adds the bind back when it emits
  `Lcl Translation` (`adapters/io/fbx/document.py`).
- **Body bones** store **quaternions only** (W, X, Y, Z) — no Euler angles.
- **Sparse keyframing:** keys exist strictly at the user-selected frame indices;
  gaps contain no keys at all.
- **Tangents** are exported **Stepped / Constant** (never auto-interpolated).
- **File format:** binary FBX 7.4 (`FBX7400`), written by the in-repo writer and
  read back through Blender.
- Imported "Refined FBX": hierarchy must include `Main`; the tool extracts pose
  snapshots from keyed frames and ignores Bézier/Linear interpolation types.

## Execution & performance rules

- All AI inference runs in a `QThread`, **batch size = 1**, isolated from the UI.
- Use **FP16** to halve model memory; call `torch.cuda.empty_cache()` after each
  successful inference.
- Video is **streamed**, never fully decoded into RAM; a single RGB frame buffer
  is captured only when the user presses `K`. The engine holds no frame history
  either — it is single-image by design, so the captured buffer is the only image
  in memory.
- Keep AI engines behind a **Model Factory** so they can be swapped from the GUI
  (CondMDI MVP; MDM and LAFAN1 later).

## Pipeline (MVP, condensed)

1. **Selective extraction** — animator marks Golden Poses; the pose engine
   processes only that frame; the 3D viewer shows the skeleton; export is a clean
   blocked FBX.
2. **Artistic filter** — animator refines the FBX in Maya/Blender and re-exports.
3. **Generative inbetweening** — tool locks human keys as hard constraints, the
   diffusion model fills the gaps, then IK cleanup pins feet (no sliding) before
   the final FBX export. *(The keys here are the refined re-import from step 2,
   not the raw captures — user decision 2026-10-29. The fill's whole machine is
   implemented and green, but its in-app entry (`G` / Inbetweens menu, wired to
   capture keys since M6) is RETIRED until this step's real position lands; it
   depends on the retarget tool that connects the refined Blender animation
   back to the production skeleton — see spec FR-GEN-05.)*

## Environment & commands

Interpreter: `.venv` at the repo root (Python 3.14). Use it by full path — no
need to activate:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-ai.txt --index-url https://download.pytorch.org/whl/cu130
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\python.exe -m pytest
```

The Blender add-on's `bpy` shell cannot run under that interpreter. Its logical
halves (`captures.py`, `picking.py`) are covered by the normal pytest run; the
rest is a headless smoke against a real Blender install:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" `
    --background --factory-startup --python-exit-code 1 `
    --python blender_addon\tests\headless_smoke.py
```

It is self-contained (it writes its own captures with the repository's writer).
A secondary window cannot be opened in `--background`, so the viewer window
itself stays a manual check — the same posture as the FBX read bridge.

## Engineering principles (required)

Every change must respect these principles. They are not optional polish — they
are the bar for a change to be acceptable.

### SOLID (applied to ports & adapters)

- **S — Single Responsibility.** One module/class, one reason to change:
  `core/models.py` holds data, `core/services.py` holds logic, each adapter wraps
  exactly one integration.
- **O — Open/Closed.** Extend behavior with new adapters/ports, not by editing
  existing ones. A new AI backend is a new adapter + model-factory entry, with no
  edits to `core/`.
- **L — Liskov Substitution.** Any port implementation must be drop-in
  replaceable; keep port contracts honest and never tighten preconditions or
  weaken postconditions in an adapter.
- **I — Interface Segregation.** Ports stay small and focused (I/O vs AI). Never
  force an adapter to implement methods it does not need.
- **D — Dependency Inversion.** High-level policy (`core/`) depends on
  abstractions (`ports/`), never on concretions (`adapters/`, Qt, torch, Blender).
  This is the same one-way rule as the architecture section.

### SDD — Spec-Driven Development

- The spec is the source of truth: `docs/Plan_AImation_Actor_EN.md` (functional
  spec) and this file (agent-facing summary). Resolve behavior/interface
  questions from the spec, not from improvisation.
- Spec first, code second: when a change alters behavior or interfaces, update the
  spec (and this summary) in the same change set that touches the code.
- Every implementation must be traceable to a spec requirement. If it is not in
  the spec, propose the spec change before writing the code.
- Where spec and code disagree, the spec wins for behavior — the FBX backend and
  pose engine decisions in this file are the standing exceptions.

### General good practices

- Small, focused changes in reviewable units; keep tests and docs next to the code
  they describe.
- Explicit over implicit; pure functions in `core/`; no hidden global state.
- Fail fast with clear errors; validate at the boundaries (adapters) and keep the
  domain free of defensive checks it should not need.
- Boy-scout rule: leave code you touch at least as clean as you found it.
- Keep the automated gates green: `ruff check` and `pytest`.

## Working conventions for agents

- Apply the engineering principles above (SOLID, SDD, good practices) to every
  change; the plan (`docs/Plan_AImation_Actor_EN.md`) wins on behavior/interface
  questions; keep this summary in sync if decisions change.
- **Superseded-plan discipline.** The plan is never rewritten to erase a decision
  this file overrides — a spec that silently loses its history cannot be audited.
  Instead every supersession gets three parts: (a) a decision section in this
  file, (b) a row in the plan's top notice table, and (c) an inline marker on
  every affected sentence there, with the original wording struck through so it
  stays visible. The Autodesk FBX SDK entry is the worked example. Follow that
  shape for the next supersession; **never leave a stale recommendation
  unmarked**, because that is exactly how a reader — or an agent — ends up
  implementing a technology this project already rejected.
- Keep `core/` and `ports/` free of third-party imports at all times.
- Add new infrastructure only as an adapter behind a port.
- `tests/` covers `core/`, `ports/`, and the pure-Python parts of the FBX
  adapter (codec, node tree, conversions, JSON → domain). The Blender subprocess
  path needs a Blender install, so it is exercised manually, not in CI.
- The Blender add-on follows the same split: `blender_addon/aimation_transpose/`
  keeps `bpy`-free modules (`captures.py`, `picking.py`, and the retarget math)
  importable by path so `tests/` covers them without Blender, while everything
  touching `bpy` is proven by `blender_addon/tests/headless_smoke.py`. Never
  import the add-on package as a package from pytest — its `__init__` imports
  `bpy`.
- **The add-on opens no window** (user decision 2026-12-01, L34). The isolated
  viewer window that showed the capture skeleton on its own is gone: it added
  nothing the animator's own viewport does not give them. The capture now lives
  in its own scene that is **never displayed** — that scene exists so the bake
  can `frame_set` the capture without moving the animator's playhead or
  re-evaluating their rig — and a mapping session links the armature *in
  addition* into the animator's scene in bind pose, unlinking it on finish and
  recording the owning scene **by name** so an object the animator owns is never
  removed. The session no longer touches the rig's parenting or collection at
  all: the rig is already in their scene, so `hold_target_rig` /
  `release_target_rig` only save and restore its `pose_position`. The session
  clock went with the window (`preview_frame`, `preview_rest`, `preview_owner`,
  their RNA callbacks, `props.owner_of` and the `frame_change_pre` handler);
  `PREVIEW_SCENE` became `CAPTURE_SCENE`, and `tag_viewer_redraw` became
  `tag_redraw`, which tags the `VIEW_3D` areas of every window because the
  capture is drawn in whichever one the animator is working in.
  `tests/test_blender_addon_window.py` bans any viewer name and any assignment to
  a `Window` property across the package, without needing Blender.
- **Blender window facts the add-on depends on** (all measured on 5.2.3):
  `Window.scene` and `Window.view_layer` are writable; `Window.width`, `height`,
  `x` and `y` are **read-only** and there is no resize operator, so a script
  cannot size a window. `bpy.data.screens.new` and `Screen.copy` do not exist,
  so a second window cannot be given a private layout — and because `Area`
  objects belong to the `Screen`, not the `Window`, anything that changes
  shading or `region_3d` of a shared screen rewrites the animator's own
  viewport. The classes are `View3DShading` / `View3DOverlay` (not
  `SpaceShading` / `SpaceOverlay`). In `--background` there is one window and
  `wm.window_new` fails its poll, so window behaviour is only ever a manual
  check. These facts are kept because they are why the window never comes back:
  it could not be sized, and it could not have a private layout, so every attempt
  to make it useful rewrote the animator's own viewport.
- **A panel cannot widen itself.** `UILayout.ui_units_x` reads like "make this
  layout this wide", and its own description is *"Fixed size along the X for items
  in this (sub)layout"*: inside a panel's `draw` it forces the width of **every
  item** the layout builds, so a value wider than the region pushes labels past the
  edge, leaves the panel tall enough to scroll and preserves a healthy Python test
  run while it does it (the broken transposition sidebar, L33). `Panel.bl_ui_units_x`
  is not the answer either — it sizes popup panels only. Column widths come from
  `layout.split(factor=...)`, which divides the width the region actually has, and
  `tests/test_blender_addon_layout.py` fails on any `ui_units_x`/`ui_units_y`
  assignment without needing Blender at all. The sidebar's default width is **280
  px** (measured in a 1200×900 window): two ~70 px names plus a mode column is the
  whole budget, so names truncate with an ellipsis and stay readable in their own
  selector.
- **A panel can never host the 3D view.** Panels draw inside a region of type
  `UI`; `VIEW_3D` is an **area** type and areas own their regions, so an
  embedded viewport at any sidebar width is not a missing feature but a platform
  impossibility (`bpy.types.Panel` has no `maximized` property either). What a
  panel *can* own is the viewer's controls, and what it cannot do is scale the
  3D view with the tab. `wm.window_fullscreen_toggle` exists
  (`WM_OT_window_fullscreen_toggle`) and `screen.screen_full_area`
  (`SCREEN_OT_screen_full_area`) exists for areas, but `Window` exposes **no
  readable fullscreen state**, so any maximize control is a blind toggle. The
  viewer this bullet used to describe no longer exists (L34) — the capture is
  drawn in the animator's own viewport during a mapping session — but the
  impossibility itself stands, and it is the reason a "3D view inside the panel"
  request can only ever be answered with a viewport of its own.
- **Bone colours and the search popup, measured on 5.2.3** (they shape the
  click-to-map surface): `BoneColor` exposes `palette` (writable, including
  `CUSTOM`), `is_custom` (**read-only**) and `custom` — a **read-only pointer**
  to a `ThemeBoneColorSet`, whose `.normal` is what actually takes the colour:
  `bone.color.palette = "CUSTOM"; bone.color.custom.normal = (r, g, b)`.
  Colours round-trip through 8-bit theme storage (0.35 reads back 0.3529), so
  comparisons need a tolerance. `Bone.color` and `PoseBone.color` are separate
  storages. `Armature.show_bone_colors` gates the display. A searchable popup is
  `window_manager.invoke_search_popup(self)` on an operator carrying
  `bl_property` + a dynamic `EnumProperty(items=callback)` (the pattern Blender's
  own `ui_translate/update_addon.py` uses — and that file's own comment warns the
  callback's `self` is not the operator's `self`). Freeze the list in `invoke`
  and let the callback only read that snapshot: the context Blender hands an
  enum callback is not the one `invoke` ran with, so anything the callback
  re-resolves from it (an owning scene, for instance) can come back empty and
  the popup draws no rows. In `--background` a dynamic enum is never evaluated
  at all — the callback is not called and `enum_items` reads empty — so popup
  contents are only ever a manual check, and refusal logic belongs in a plain
  function the smoke can call. **`from __future__ import annotations` breaks any
  callback written inside a property annotation**: the annotation stays a
  *string*, and the function Blender builds from it runs in a namespace that does
  not carry the module's own bindings, so
  `items=lambda self, context: _items(self, context)` raises
  `NameError: name '_items' is not defined` every time it runs. Blender swallows
  it, so the surface draws nothing while Python-side checks stay green — a search
  popup opened with zero rows for three sessions because of exactly this
  (measured on 5.2.3). Names resolved while the annotation is *evaluated*
  (`default=SOME_CONSTANT`, `update=_on_folder`) are fine either way, and
  definition order does not matter: a helper defined *above* the class fails like
  one defined below it, so the future import is the whole story. A module whose
  property annotation needs a callback must therefore either drop the future
  import or pass a module-level function reference instead of a lambda, and
  `tests/test_blender_addon_annotations.py` enforces it without Blender. And a
  modal operator can only be
  invoked interactively: in `--background`,
  `bpy.ops.<id>('INVOKE_DEFAULT')` prints *"Invalid operator call"* and returns
  `{'PASS_THROUGH'}` without ever reaching `invoke`, so modal refusal conditions
  belong in a plain, directly-testable function.
