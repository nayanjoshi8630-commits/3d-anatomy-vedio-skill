# 3D Anatomy Asset Sourcing & License Boundaries

## Strict Isolation Rule
Never merge **CC BY 4.0** female anatomy assets into **CC BY-SA 4.0** male files (such as Z-Anatomy). Keep one `.glb` / `.blend` and one `.manifest.json` per sex and upstream dataset.

## Recommended Open-Source Sources

### Male Musculature (Individual Muscles)
- **Z-Anatomy** (`CC BY-SA 4.0`): Retopologized from BodyParts3D, organized by TA2 (731 muscle meshes).
  - Source: `https://github.com/Z-Anatomy/Models-of-human-anatomy` or Zenodo (`10.5281/zenodo.4953712`).
  - **Publishable Filter (`--publishable`):** Always strip the 15 non-commercial/unlicensed structures (Dundee inner ear, Lissie Cowley kidney, UW white matter/Brainder) before publishing.
  - **Blender Version Note:** Open legacy `Startup.blend` in Blender 3.6–4.0 (with addon scripts disabled) to run `scripts/prep_anatomy_glb.py` once, then use the exported `.glb` in Blender 4.5+ / 5.x or Remotion.
- **BodyParts3D** (`CC BY 4.0` via NBDC / DBCLS): 411 FMA-indexed male skeletal muscles.
  - Source: `https://lifesciencedb.jp/bp3d/` and `https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html`.

### Female Anatomy (Coverage & Options)
No single open-source permissive dataset currently ships a complete, individually sculpted female skeletal muscle system. Choose the tier matching your project:
1. **Open-Source CC BY 4.0 Composite:**
   - **HuBMAP Human Reference Atlas (HRA)** (`CC BY 4.0`): Female trunk, pelvis, spine, and organ geometry (lacks upper-body skeletal muscles).
   - **TCIA Healthy-Total-Body-CTs** (`CC BY 4.0` NIfTI segmentations): Whole-body female anatomical proportions (coarser muscle-group granularity).
2. **Commercial Turnkey Female Écorché (Full Individual Muscles):**
   - **Kabe-Tech** (673 female / 939 male TA/FMA-named meshes) or **SciePro** (984 female meshes). Store under `assets/female_musculature.glb` with `"license": "Commercial"` in its isolated manifest.

## Verification Checklist
1. Run `prep_anatomy_glb.py` with `--python-exit-code 1` and `--publishable`.
2. Run `inspect_meshes.py` to generate `assets/mesh_inventory_male.json` and `assets/mesh_inventory_female.json`.
3. Confirm outer skin layers and `.g` / `FONT` / `CURVE` labels are absent from the exported inventory.
