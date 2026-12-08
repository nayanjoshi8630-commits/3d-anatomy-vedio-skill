# Anatomical Ontology Crosswalk & Laterality Guide

## Why Deterministic Resolution Is Mandatory
Never guess 3D mesh names directly from natural language. Every anatomical prompt must pass through `scripts/resolve_anatomy.py` so colloquial terms (`"quads"`, `"rotator cuff"`, `"calves"`), Latin names, and UK/US variants resolve deterministically to canonical **TA2** (FIPAT 2019), **FMA**, and **UBERON** identifiers.

## Laterality Rules
- **TA2** records bilateral pairs in the singular (e.g., *Rectus femoris*), whereas Z-Anatomy and normalized `.glb` assets use `.l` / `.r` suffixes.
- `resolve_anatomy.py` parses `left`, `right`, `bilateral`, `sinister`/`dexter`, and trailing `.l`/`.r` qualifiers automatically.
- Midline structures (e.g., *Diaphragm*) ignore paired laterality flags.

## Fail-Closed `MISSING_STRUCTURE` Guarantee
When `--inventory assets/mesh_inventory_<sex>.json` is passed:
1. The script verifies that the inventory's `sex` matches `--sex` (preventing accidental cross-sex swaps).
2. If any resolved muscle is absent from the atlas (for example, querying an upper-body muscle against a female trunk-only atlas), the script exits with code `2` and emits `MISSING_STRUCTURE`. Never substitute an unrelated mesh.

## Layer Peeling Hint
Each muscle entry includes a `layer` field (`superficial`, `intermediate`, or `deep`). When `needs_layer_peeling` is `true` in the JSON output, Chunk 5 automatically peels overlying superficial musculature to expose the deep target.

## Extending the Crosswalk
Add new entries to `assets/ta2_fma_uberon_crosswalk.json` using TA2Viewer (`ta2viewer.openanatomy.org`) or Wikidata TA2/FMA/UBERON links, preserving bibliographic attribution to FIPAT (2019).
