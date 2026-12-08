# Bundled Atlas Attribution & License Isolation

Each sex is a separate, license-isolated atlas. Never merge them into one file.

## Male: `male_musculature.glb` (CC BY-SA 4.0)
- Source: Z-Anatomy, https://github.com/Z-Anatomy/Models-of-human-anatomy (`Startup.blend`).
- Credit: "Z-Anatomy - The libre 3D atlas of anatomy - CC-BY-SA 4.0" (Gauthier Kervyn, Marcin Zielinski);
  "BodyParts3D - The Database Center for Life Science - CC-BY-SA 2.1 Japan" (Kousaku Okubo).
- Processing: `prep_anatomy_glb.py --publishable` (skin, labels and non-commercial structures removed:
  inner ear, kidney, white matter), normalized to 1.75 m. Musculoskeletal system only.
- 1,370 individually named meshes (muscles, bones, ligaments); works with `resolve_anatomy.py` (TA2 / FMA / UBERON).
- Known quirk: this file was normalized before `prep_anatomy_glb.py` ignored zero-geometry landmark markers, so the
  body stands ~1.51 m tall with soles at z=0.20 m instead of 1.75 m at z=0. All scripts measure real bounds, so
  renders and `apply_motion.py` are unaffected. Regenerate with the current prep script to get exact 1.75 m.
- Derivatives must be shared under CC BY-SA 4.0.

## Female: `female_musculature.glb` (CC BY 4.0)
- Source: "Female Body Muscular System - Anatomy Study" by Ruslan Gadzhiev,
  https://sketchfab.com/3d-models/female-body-muscular-system-anatomy-study-9a596b6c24b344bfbe6bb5246290df0e
- License: CC BY 4.0. Credit the author when publishing videos made with it.
- Processing: normalized to 1.65 m; `--keep-all-systems` (meshes carry no anatomical names).
- **Limitation:** only 3 meshes, split by vertex count, not by muscle. Whole-body renders and orbits work.
  Per-muscle highlighting, peeling and labels do NOT: `resolve_anatomy.py --sex female` correctly fails
  closed with `MISSING_STRUCTURE`. For per-muscle female work, add a named-mesh atlas (see
  `references/license_boundaries.md`) as a new `female_musculature.glb`.

Regenerate with `prep_anatomy_glb.py` (needs Blender or the `bpy` pip module; import a GLB source into a
`.blend` first, since the script operates on the open scene). Raw sources live in the git-ignored `raw/`.

## Getting the GLB files
Both `.glb` files are Git LFS objects. After cloning run `git lfs pull`. If they are missing from the
remote, regenerate them as described above or push them with `git lfs push --all origin main`.
