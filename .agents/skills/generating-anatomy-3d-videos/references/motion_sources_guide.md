# Deterministic 3D Skeletal Motion Sources (No Pixel-Video Generators)

Do **not** use generative pixel-video models (text-to-video diffusion) to animate anatomical bodies; they hallucinate joint angles, distort muscle insertions, and break TA2 label alignment. Instead, drive the rigged male or female anatomical mesh with **3D skeletal keyframes (`.bvh`, `.fbx`, `.glb`)** and render deterministically in Blender.

## 1. Free Mocap & Pose Libraries (Fastest, Zero GPU Needed)
- **Mesh2Motion (CC0 — Recommended Open Source):** `https://mesh2motion.org/` — 170+ free personal & commercial CC0 animations with Blender source rigs on GitHub, exporting directly to `.glb` or `.fbx`.
- **CMU Graphics Lab Mocap Database (Free BVH):** Large archive of real human optical motion capture converted to `.bvh` for Blender retargeting.
- **Cinevva Animation Library (CC0):** 260 CC0 humanoid clips exporting `.bvh` and `.glb` plus a native Blender rig add-on.
- **Mixamo (Free with Adobe account):** Standard humanoid `.fbx` library with auto-rigging (commercial use permitted in rendered outputs; do not redistribute raw Mixamo files).

## 2. Open-Source & Free-Tier AI Text-to-Motion (Custom Exercise Prompts)
When a specific exercise is missing from stock libraries, generate skeletal keyframes from a concrete physical-verb prompt:
- **Tencent HY-Motion 1.0 (Open-Source Local Weights):** Text-to-3D human skeletal motion model for local GPU inference.
- **Tencent FlowHMR (Open-Source Video-to-Motion):** Built on HY-Motion; converts phone exercise videos directly into `.fbx` skeletal motion on a 12 GB+ consumer GPU.
- **Cinevva Prompt Animations / QuickMagic Text-to-Motion:** Browser-based text-to-motion generators with free tiers exporting `.bvh`, `.fbx`, or `.glb` (1–10 s clips).

### Prompt-Writing Rules for Text-to-Motion
- Start with one clear subject ("A person").
- Use concrete physical verbs, explicit left/right directions, speed, and starting/ending stance (e.g., *"A person stands with feet shoulder-width apart, lowers slowly into a deep squat keeping knees aligned over toes, pauses briefly at the bottom, and stands back up to upright stance."*).

## 3. Blender Retargeting Checklist
1. Preserve an untouched copy of the downloaded `.bvh` / `.fbx` clip under `raw/motion/`.
2. Match source and target rest pose (T-pose or A-pose) and frame rate (`30 fps`) before retargeting.
3. Retarget root, pelvis, spine, and limb chains onto the rigged anatomy armature (using Rokoko Studio Live for Blender or Blender's built-in Bone Constraints / ARP), then bake keyframes before running `scripts/render_scene.py`.
