# Headless Blender EEVEE Next & Cycles Guardrails

## 1. Strict Left-to-Right CLI Flag Order
Blender evaluates arguments sequentially. Always place `-b` first, `--python-exit-code 1` before `-P`, and any Cycles device flags after `--`:
```bash
blender --gpu-backend vulkan -b --python-exit-code 1   -P scripts/render_scene.py --   --input assets/male_musculature.glb   --resolved-json output/resolved.json   --camera orbit --output-dir output/frames
```

## 2. EEVEE Next Engine IDs & Headless OS Support
- Engine IDs shifted across releases (`BLENDER_EEVEE_NEXT` in 4.2–4.4 vs. `BLENDER_EEVEE` in newer builds). Always verify with `scripts/detect_gpu.py`.
- **Linux GPU:** Native headless EGL or Vulkan 1.1+ (default in Blender 5.3 via `--gpu-backend vulkan`). Do not wrap in `Xvfb` when native EGL/Vulkan is available.
- **Docker NVIDIA:** Pass `--gpus all -e NVIDIA_DRIVER_CAPABILITIES=all` so `graphics` capabilities are exposed alongside `compute` (prevents `EGL_BAD_MATCH`).
- **Windows Headless:** EEVEE Next does not support headless Windows sessions; use `--engine cycles` or the Remotion escape hatch.

## 3. Cycles OptiX vs. CUDA Fallback
- `scripts/render_scene.py` calls `prefs.refresh_devices()` automatically and selects `OPTIX` -> `CUDA` -> `METAL` -> `HIP` -> `ONEAPI` -> `CPU`.
- OptiX requires RTX hardware and NVIDIA driver >= 575; older drivers fall back to CUDA cleanly.

## 4. Heaviest-Frame VRAM Test
Before rendering a 120–300 frame sequence on dense multi-million-triangle anatomy, run a single-frame check:
```bash
blender -b --python-exit-code 1 -P scripts/render_scene.py --   --input assets/male_musculature.glb --resolved-json output/resolved.json   --test-frame 1 --output-dir output/test
```
Inspect GPU memory via `nvidia-smi` and confirm the log names your hardware GPU (not Mesa `llvmpipe`).
