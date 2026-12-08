# Remotion + React Three Fiber Escape Hatch Patterns

Use `assets/RemotionAnatomyComp.tsx` when synchronized React captions, 2D callout cards, or serverless cloud rendering are prioritized over Blender PBR shaders.

## 1. Non-Negotiable Determinism Rule
- Drive **every** camera angle, rotation, muscle highlight, and fade strictly from `useCurrentFrame()` and `useVideoConfig()`.
- **Never** use React Three Fiber's `useFrame()` delta loop (Remotion renders frames in parallel out of order).

## 2. Headless Chromium `--gl` Flags
Inspect GPU readiness first via `npx remotion gpu`.
- **Remotion 5.0+:** `angle` is the default with automatic SwiftShader fallback.
- **Remotion 4.0 (Desktop GPU):** `--gl=angle`
- **Linux GPU Server:** `--chrome-mode=chrome-for-testing --gl=angle-egl` (or `--gl=vulkan`)
- **CPU / Lambda / Cloud Run / GitHub Actions:** `--gl=swangle`

## 3. GPU Memory Hygiene
- Load `.glb` assets via `useGLTF` (prefer Meshopt-compressed GLBs from Chunk 2).
- Memoize shared `MeshStandardMaterial` and `BufferGeometry` instances outside render loops and call `.dispose()` on unmount.
- Split long 4K renders into smaller frame ranges when using `--gl=angle` to avoid Chromium memory growth.
