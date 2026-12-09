---
name: generating-anatomy-3d-videos
description: Generates anatomically accurate 3D human musculature videos for male and female bodies with TA2-verified muscle highlighting, shader-level layer peeling, non-crossing 2D labels, and BT.709 H.264 MP4 encoding. Use when asked to render, isolate, or animate 3D human muscles or full-body écorché explainers. Do not use for static 2D diagrams, clinical radiology diagnosis, or interactive web viewers.
---

# Generating Anatomy 3D Videos

## Non-Negotiable Operating Rules
1. **Treat scripts as black boxes.** Inspect any script in `scripts/` via `--help` before running; do not read full script source into context unless debugging an error.
2. **Enforce strict license isolation.** Never merge `CC BY 4.0` female anatomy assets with `CC BY-SA 4.0` male files. Keep separate `.glb` and `.manifest.json` files per sex (see `references/license_boundaries.md`).
3. **Never guess mesh names.** Resolve every muscle name, laterality (`left`/`right`/`bilateral`), and group expansion through `scripts/resolve_anatomy.py`. Fail closed on `MISSING_STRUCTURE` or `SEX_MISMATCH`.
4. **Always enforce non-zero Blender exit codes.** Pass `--python-exit-code 1` before `-P` on every Blender CLI call.
5. **Never skip QA.** A video is not done until `scripts/qc_media.py` exits `0`.

## End-to-End 6-Step Pipeline

### Step 1: Hardware & Engine Preflight
```bash
python3 scripts/detect_gpu.py
```
- **Default (Linux GPU):** Blender EEVEE Next (`--gpu-backend vulkan` when Vulkan hardware is present).
- **Escape Hatch A (Headless Windows / No GPU / High-End Path Tracing):** Blender Cycles (`--engine cycles`, auto-selects `OPTIX -> CUDA -> METAL -> CPU`).
- **Escape Hatch B (React Captions / Voiceover Focus):** Remotion + `@remotion/three` (`assets/RemotionAnatomyComp.tsx`; see `references/remotion_r3f_patterns.md`).

### Step 2: Normalize Single-Sex 3D Atlas (One-Time Offline Prep)
```bash
blender -b raw/source.blend --python-exit-code 1 -P scripts/prep_anatomy_glb.py --   --sex male --atlas z-anatomy --license "CC BY-SA 4.0" --publishable   --output-glb assets/male_musculature.glb

python3 scripts/inspect_meshes.py   --input assets/male_musculature.glb --sex male   --output assets/mesh_inventory_male.json
```

### Step 3: Resolve Target Muscles (TA2 / FMA / UBERON)
```bash
python3 scripts/resolve_anatomy.py   --query "<muscles or group>" --sex <male|female>   --inventory assets/mesh_inventory_<sex>.json   > output/resolved.json
```

### Step 3b: Attach Skeletal Motion (Exercise Videos Only)
Animate with 3D skeletal clips (`.bvh` / `.fbx` / `.glb`), never pixel-level AI video generators (see `references/motion_sources_guide.md` for free mocap libraries and text-to-motion prompt rules).
```bash
blender -b --python-exit-code 1 -P scripts/apply_motion.py --   --anatomy assets/<sex>_musculature.glb --sex <male|female>   --motion raw/motion/<clip>.bvh --motion-source mocap_library --provider cmu_mocap_bvh   --output-blend output/<job_id>.blend
```
- Output JSON gives `render_hint` (`--frames N --fps 30`); render `output/<job_id>.blend` in Step 4 with that frame count.
- The bundled atlases have no rig. The script scales the clip to the atlas, resamples to 30 fps, and binds each mesh to its nearest bone (`rigid-bone`, needs >= 20 meshes, so male only). A T-pose clip is auto-fitted to the atlas's arm angle (`--anatomy-arm-deg`, `--no-arm-fit`). Use `--yaw-deg 180` if the figure faces away.
- Fails closed with `UNSEGMENTED_ATLAS` for the 3-mesh female atlas; `--bind auto-weights` is experimental whole-body skinning only.
- Rigid binding shows seams at joints. Always render and inspect a `--test-frame` at the pose extreme before the full sequence.
- Verify the tool chain offline with `python3 scripts/apply_motion.py --self-test` (needs `pip install bpy` or Blender).

### Step 4: Headless 3D Render (Test Frame First, Then Sequence)
Static pose, no peeling (single stage):
```bash
# Heaviest-frame VRAM & framing dry run:
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input assets/<sex>_musculature.glb --resolved-json output/resolved.json   --camera orbit --resolution 1080p --test-frame 1 --output-dir output/test
# Full PNG sequence render:
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input assets/<sex>_musculature.glb --resolved-json output/resolved.json   --camera orbit --resolution 1080p --frames 120 --fps 30 --output-dir output/frames
```
For motion jobs use `--input output/<job_id>.blend` and `--frames` from Step 3b. Use `--resolution 4k` for thin callout lines.

### Step 5: Layer Peeling, Ray-Cast Occlusion & Non-Crossing 2D Labels
If `needs_layer_peeling` is `true` (or any label would sit behind fascia), use three stages so the peel shaders survive rendering. `render_scene.py` otherwise resets all materials, and `peel_and_project.py` needs a scene that already has a camera:
```bash
# 5a. Build the scene (materials, lights, animated camera) without rendering:
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input <asset.glb|job.blend> --resolved-json output/resolved.json --camera lateral_left   --frames N --resolution 1080p --setup-only --save-blend output/scene.blend --output-dir output/frames
# 5b. Peel superficial layers and compute per-frame label anchors (run on the saved scene):
PEEL=$(python3 scripts/list_peel_candidates.py --inventory assets/mesh_inventory_<sex>.json)
blender -b output/scene.blend --python-exit-code 1 -P scripts/peel_and_project.py --   --resolved-json output/resolved.json --peel-meshes "$PEEL" --peel-mode fade --peel-start 10 --peel-end 40   --frames N --output-json output/anchors.json --save-blend output/scene_peeled.blend
# 5c. Render the peeled scene as-is (add --test-frame K first), then composite labels:
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input output/scene_peeled.blend --prepared --output-dir output/frames
python3 scripts/layout_labels.py   --anchors output/anchors.json   --frames-dir output/frames   --output-dir output/labeled_frames
```
Anchors with `visible: false` are not labeled, so labels appear only once their muscle is exposed. See `references/labeling_and_peeling_guide.md`.

### Step 6: Color-Accurate BT.709 Encode & Fail-Closed QA Gate
```bash
bash scripts/encode_bt709.sh   --frames-dir output/labeled_frames   --fps 30 --crf 18   --output output/final_anatomy.mp4

python3 scripts/qc_media.py   --input output/final_anatomy.mp4   --aspect 16:9   --extract-keyframes output/qc_spotcheck
```

## 4-Role Exercise Video Loop
For batch exercise explainers, follow `references/multi_agent_orchestrator.md`. Roles stay decoupled; state lives in a file, never in memory.
1. **Exercise Script Agent:** claims a job (`scripts/job_tracker.py --state output/jobs_state.json claim`) and writes a phase-based `storyboard.json` (`assets/storyboard_schema.json`; template: `assets/example_storyboard_squat.json`). Gate: `python3 scripts/validate_storyboard.py --storyboard <path> --verify-muscles --inventory assets/mesh_inventory_<sex>.json` must report `pass`.
2. **Creator / Render Agent:** resolves muscles (Step 3), attaches motion via `scripts/apply_motion.py` (Step 3b), then runs Steps 4-6 (render, peel/label, BT.709 encode).
3. **Reviewer / QA Agent:** runs `scripts/qc_media.py --input output/<job_id>.mp4 --aspect 16:9 --extract-keyframes output/qc_<job_id>`, inspects `qc_start.png`, `qc_mid.png`, `qc_late.png`, and answers `PASS` or `REWORK`.
4. **State Tracker:** `scripts/job_tracker.py` with states `incomplete`, `in_progress`, `rework` (max 3 retries), `completed`, `escalated`. `pass --job-id <id> --output-mp4 output/<job_id>.mp4` completes a job; `rework --job-id <id> --reason <why> --fix <instruction>` requeues it; the third rework exits `2` (`escalated`), so stop and ask the user.

## Done When
- `resolve_anatomy.py` exited `0` with verified TA2/FMA/UBERON IDs and zero `MISSING_STRUCTURE` errors.
- `layout_labels.py` exited `0` with `total_leader_crossings == 0`.
- `qc_media.py` exited `0` (`h264`, `yuv420p`, `bt709`, `tv` range, black frames <= 8%, silence <= 12%).
- Exercise jobs: `validate_storyboard.py` reported `pass` and `job_tracker.py` marked the job `completed` after a QA `PASS`.
- Upstream atlas attribution (FIPAT TA2 + selected male/female dataset license) is preserved.

## Bundled Atlases
`assets/male_musculature.glb` (Z-Anatomy, CC BY-SA 4.0, 1,370 named meshes) and `assets/female_musculature.glb`
(Gadzhiev, CC BY 4.0, 3 unnamed meshes) ship with matching `.manifest.json` and `mesh_inventory_<sex>.json`.
Per-muscle work (Steps 3-5) is male-only until a named-mesh female atlas is added; female currently supports
whole-body renders. Credits and limits: `assets/ATTRIBUTION.md`.
Motion binding, per-muscle exercise videos and the 4-role loop are male-only for the same reason.
