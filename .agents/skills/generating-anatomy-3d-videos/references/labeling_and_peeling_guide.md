# Layer Peeling, Occlusion Ray-Casting & Boundary Labeling Guide

## 1. Blender 4.2+ EEVEE Next Layer Peeling
- Legacy `Alpha Blend` / `Alpha Clip` modes were removed in Blender 4.2+. `scripts/peel_and_project.py` sets `mat.surface_render_method = "BLENDED"` with backface culling enabled for smooth fascia/muscle fades without dithered stippling.
- For anatomical cross-sections, use `--peel-mode clip_plane`, which drives a shader-level `Separate XYZ` + `Math` alpha cutoff from an animated `PeelClipController` Empty—avoiding slow or crashing Boolean modifiers on multi-million-triangle anatomy meshes.
- **Stage order matters.** `render_scene.py` resets materials, and `peel_and_project.py` needs a camera. Run `render_scene.py --setup-only --save-blend` -> `peel_and_project.py` on that .blend (`--save-blend`) -> `render_scene.py --prepared`. Keep `--frames` identical across stages. `scripts/list_peel_candidates.py` lists fascia/tract/retinaculum/aponeurosis meshes for `--peel-meshes`.

## 2. Ray-Cast Occlusion Filtering
- Every target muscle's representative surface vertex is projected via `world_to_camera_view()` and checked against `scene.ray_cast()` from the camera.
- Back-facing or occluded structures are automatically flagged `visible: false` so labels never float over blocking tissue.

## 3. Non-Crossing Boundary Labels & `yuv420p` Legibility
- `scripts/layout_labels.py` partitions visible anchors into left and right margin columns, sorts them vertically, routes two-segment leaders with temporal damping, then re-enforces minimum gaps and swaps label slots until no leaders cross.
- Every run asserts `total_leader_crossings == 0` (exits with code `2` if any crossing is detected).
- Callout text and leader lines use high-contrast white strokes with dark halos rendered at **2× supersampling** in Pillow so diagonal lines and text stay razor-sharp after `yuv420p` H.264 chroma subsampling in Chunk 6.
