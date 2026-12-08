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

### Step 4: Headless 3D Render (Test Frame First, Then Sequence)
```bash
# Heaviest-frame VRAM & framing dry run:
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input assets/<sex>_musculature.glb --resolved-json output/resolved.json   --camera orbit --resolution 1080p --test-frame 1 --output-dir output/test

# Full PNG sequence render:
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input assets/<sex>_musculature.glb --resolved-json output/resolved.json   --camera orbit --resolution 1080p --frames 120 --fps 30 --output-dir output/frames
```
*(Use `--resolution 4k` when scenes contain thin colored vascular/muscle callout lines.)*

### Step 5: Layer Peeling, Ray-Cast Occlusion & Non-Crossing 2D Labels
If `needs_layer_peeling` is `true` in `output/resolved.json`, peel overlying superficial muscles via `scripts/peel_and_project.py` (see `references/labeling_and_peeling_guide.md`), then project and composite 2× supersampled labels:
```bash
python3 scripts/layout_labels.py   --anchors output/anchors.json   --frames-dir output/frames   --output-dir output/labeled_frames
```

### Step 6: Color-Accurate BT.709 Encode & Fail-Closed QA Gate
```bash
bash scripts/encode_bt709.sh   --frames-dir output/labeled_frames   --fps 30 --crf 18   --output output/final_anatomy.mp4

python3 scripts/qc_media.py   --input output/final_anatomy.mp4   --aspect 16:9   --extract-keyframes output/qc_spotcheck
```

## Done When
- `resolve_anatomy.py` exited `0` with verified TA2/FMA/UBERON IDs and zero `MISSING_STRUCTURE` errors.
- `layout_labels.py` exited `0` with `total_leader_crossings == 0`.
- `qc_media.py` exited `0` (`h264`, `yuv420p`, `bt709`, `tv` range, black frames <= 8%, silence <= 12%).
- Upstream atlas attribution (FIPAT TA2 + selected male/female dataset license) is preserved.

## Bundled Atlases
`assets/male_musculature.glb` (Z-Anatomy, CC BY-SA 4.0, 2,500 named meshes) and `assets/female_musculature.glb`
(Gadzhiev, CC BY 4.0, 3 unnamed meshes) ship with matching `.manifest.json` and `mesh_inventory_<sex>.json`.
Per-muscle work (Steps 3-5) is male-only until a named-mesh female atlas is added; female currently supports
whole-body renders. Credits and limits: `assets/ATTRIBUTION.md`.
