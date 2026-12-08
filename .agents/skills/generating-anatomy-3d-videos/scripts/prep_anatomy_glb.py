#!/usr/bin/env python3
"""Headless Blender preprocessor for license-isolated male & female anatomy assets.

Run via Blender:
  blender -b input.blend --python-exit-code 1 -P scripts/prep_anatomy_glb.py -- \
    --sex male --atlas z-anatomy --license "CC BY-SA 4.0" \
    --publishable --output-glb assets/male_musculature.glb
"""

import argparse
import hashlib
import json
import math
import os
import sys
from datetime import datetime, timezone

# Non-commercial or unlicensed structures inside Z-Anatomy that must be stripped
# for publishable / commercial-safe builds.
Z_ANATOMY_NC_PATTERNS = (
    "inner ear",
    "cochlea",
    "semicircular",
    "vestibule",
    "organ of corti",
    "kidney",
    "renal",
    "white matter",
    "brainder",
    "fasciculus",
    "corona radiata",
)

# Collection suffixes to strip so full musculature is exposed without skin/labels.
SKIN_AND_LABEL_SUFFIXES = (
    "integumentary",
    "skin",
    "label",
    "labels",
    "annotation",
    "text",
)

# Collection suffixes to keep by default for musculoskeletal explainers.
DEFAULT_KEEP_SUFFIXES = (
    "muscular system",
    "skeletal system",
    "articular system",
    "joints",
    "muscles",
    "bones",
)

TEXT_MESH_PATTERNS = (
    "fasciae",
    ".g",
    "label",
    "text",
)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Normalize, clean, and export a license-isolated 3D anatomy atlas (GLB/BLEND + manifest)."
    )
    parser.add_argument(
        "--sex",
        required=True,
        choices=["male", "female"],
        help="Biological sex of this isolated atlas. Never mix male and female into one file.",
    )
    parser.add_argument(
        "--atlas",
        required=True,
        help="Upstream atlas identifier (e.g., z-anatomy, bodyparts3d, hubmap-hra, tcia-ct, commercial).",
    )
    parser.add_argument(
        "--license",
        required=True,
        dest="license_spdx",
        help='Upstream license string (e.g., "CC BY-SA 4.0", "CC BY 4.0", "Commercial").',
    )
    parser.add_argument(
        "--output-glb",
        required=True,
        help="Destination path for the cleaned, normalized .glb file.",
    )
    parser.add_argument(
        "--output-blend",
        default=None,
        help="Optional destination path to also save a normalized .blend file.",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="Destination path for the JSON atlas manifest (defaults to <output-glb>.manifest.json).",
    )
    parser.add_argument(
        "--publishable",
        action="store_true",
        help="Strip Z-Anatomy non-commercial/unlicensed structures (inner ear, kidney, UW white matter).",
    )
    parser.add_argument(
        "--keep-all-systems",
        action="store_true",
        help="Keep non-musculoskeletal internal organs instead of isolating musculoskeletal systems.",
    )
    parser.add_argument(
        "--attribution",
        default=None,
        help='Attribution string preserved in the manifest (e.g., "Z-Anatomy - CC-BY-SA 4.0; BodyParts3D").',
    )
    parser.add_argument(
        "--source-url",
        default=None,
        help="Upstream source URL recorded in the manifest.",
    )
    parser.add_argument(
        "--rotate-x-deg",
        type=float,
        default=0.0,
        help="Optional X-axis rotation in degrees to stand supine models upright before applying transforms.",
    )
    parser.add_argument(
        "--target-height-m",
        type=float,
        default=1.75,
        help="Normalize standing height in meters (default: 1.75 m; set 0 to keep native scale).",
    )
    return parser.parse_args(argv)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def name_matches_any(name: str, patterns: tuple[str, ...]) -> bool:
    low = name.lower()
    return any(p in low for p in patterns)


def collection_matches_suffix(col_name: str, suffixes: tuple[str, ...]) -> bool:
    low = col_name.strip().lower()
    return any(low.endswith(s) or s in low for s in suffixes)


def run_blender_prep(args: argparse.Namespace) -> dict:
    import bpy
    from mathutils import Vector

    removed = {
        "non_mesh_objects": 0,
        "text_and_label_meshes": 0,
        "skin_or_excluded_system_meshes": 0,
        "nc_encumbered_meshes": 0,
        "not_in_view_layer": 0,
        "empty_geometry_meshes": 0,
    }

    # 1. Unhide all collections and view-layer exclusions so nothing is silently skipped
    for col in bpy.data.collections:
        col.hide_viewport = False
        col.hide_render = False

    def unexclude_layer_collections(layer_col):
        layer_col.exclude = False
        layer_col.hide_viewport = False
        for child in layer_col.children:
            unexclude_layer_collections(child)

    unexclude_layer_collections(bpy.context.view_layer.layer_collection)

    # 2. Identify objects to remove. Objects that exist in the file but are not linked
    # into the active view layer (orphaned/unlinked collections) cannot be selected or
    # exported; drop them instead of crashing in select_set().
    layer_objects = set(bpy.context.view_layer.objects)
    to_remove = []
    for obj in list(bpy.data.objects):
        if obj not in layer_objects:
            to_remove.append((obj, "not_in_view_layer"))
            continue

        # Purge FONT, CURVE, EMPTY label holders, cameras, lights
        if obj.type in {"FONT", "CURVE", "SURFACE", "META", "GPENCIL", "GREASEPENCIL"}:
            to_remove.append((obj, "non_mesh_objects"))
            continue

        if obj.type != "MESH":
            continue

        # Zero-polygon landmark markers (e.g., Z-Anatomy "(Medial lacunar node).l") never export
        # but their origins would stretch the bounding box used for height normalization.
        if len(obj.data.polygons) == 0:
            to_remove.append((obj, "empty_geometry_meshes"))
            continue

        col_names = [c.name for c in obj.users_collection]

        # Strip outer skin / integumentary and label collections
        if any(collection_matches_suffix(c, SKIN_AND_LABEL_SUFFIXES) for c in col_names):
            to_remove.append((obj, "skin_or_excluded_system_meshes"))
            continue

        # Strip Z-Anatomy .g labels and stray text meshes
        low_name = obj.name.lower()
        if low_name.endswith(".g") or name_matches_any(low_name, TEXT_MESH_PATTERNS):
            to_remove.append((obj, "text_and_label_meshes"))
            continue

        # Strip non-commercial / unlicensed Z-Anatomy structures when --publishable is set
        if args.publishable and name_matches_any(low_name, Z_ANATOMY_NC_PATTERNS):
            to_remove.append((obj, "nc_encumbered_meshes"))
            continue

        # Optionally restrict to musculoskeletal collections (matched by suffix, not numeric prefix)
        if not args.keep_all_systems and col_names:
            if not any(collection_matches_suffix(c, DEFAULT_KEEP_SUFFIXES) for c in col_names):
                to_remove.append((obj, "skin_or_excluded_system_meshes"))
                continue

    for obj, reason in to_remove:
        bpy.data.objects.remove(obj, do_unlink=True)
        removed[reason] += 1

    # 3. Force dependency graph update before reading world-space bounds
    bpy.context.view_layer.update()

    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(
            "No mesh objects remain after filtering. Check collection names or retry with --keep-all-systems."
        )

    # 4. Clear parent relationships while preserving world transforms
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.hide_viewport = False
        obj.hide_render = False
        obj.hide_set(False)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")

    # Mirrored L/R parts (e.g., Z-Anatomy ".l"/".r") share mesh data; transform_apply
    # refuses multi-user data, so give every object its own mesh copy first.
    for obj in meshes:
        if obj.data.users > 1:
            obj.data = obj.data.copy()

    # Optional upright rotation (e.g., supine -> standing)
    if abs(args.rotate_x_deg) > 1e-6:
        rad = math.radians(args.rotate_x_deg)
        for obj in meshes:
            obj.rotation_euler.x += rad
        bpy.context.view_layer.update()

    # Apply transforms cleanly
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.context.view_layer.update()

    # 5. Compute combined world-space bounding box and normalize height/origin
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    total_tris = 0

    for obj in meshes:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            min_v.x = min(min_v.x, wc.x)
            min_v.y = min(min_v.y, wc.y)
            min_v.z = min(min_v.z, wc.z)
            max_v.x = max(max_v.x, wc.x)
            max_v.y = max(max_v.y, wc.y)
            max_v.z = max(max_v.z, wc.z)
        total_tris += sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)

    height = max_v.z - min_v.z
    center_x = (min_v.x + max_v.x) * 0.5
    center_y = (min_v.y + max_v.y) * 0.5
    scale_factor = (args.target_height_m / height) if (args.target_height_m > 0 and height > 1e-6) else 1.0

    for obj in meshes:
        obj.location.x -= center_x
        obj.location.y -= center_y
        obj.location.z -= min_v.z
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

    if abs(scale_factor - 1.0) > 1e-5:
        for obj in meshes:
            obj.scale = (scale_factor, scale_factor, scale_factor)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    bpy.context.view_layer.update()

    # 6. Export normalized GLB (and optional .blend)
    out_glb = os.path.abspath(args.output_glb)
    os.makedirs(os.path.dirname(out_glb), exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=out_glb,
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_apply=True,
        export_normals=True,
        export_materials="EXPORT",
    )

    out_blend = None
    if args.output_blend:
        out_blend = os.path.abspath(args.output_blend)
        os.makedirs(os.path.dirname(out_blend), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=out_blend)

    # 7. Write license-isolated atlas manifest
    manifest_path = os.path.abspath(args.manifest or f"{out_glb}.manifest.json")
    manifest = {
        "schema_version": "1.0.0",
        "sex": args.sex,
        "atlas_id": args.atlas,
        "license": args.license_spdx,
        "publishable_filtered": bool(args.publishable),
        "license_isolated": True,
        "attribution": args.attribution,
        "source_url": args.source_url,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "files": {
            "glb": os.path.basename(out_glb),
            "glb_sha256": sha256_file(out_glb),
            "blend": os.path.basename(out_blend) if out_blend else None,
        },
        "stats": {
            "mesh_count": len(meshes),
            "triangle_count": total_tris,
            "original_height_units": round(height, 4),
            "normalized_height_m": args.target_height_m if args.target_height_m > 0 else round(height, 4),
            "removed": removed,
        },
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return {"status": "ok", "output_glb": out_glb, "manifest": manifest_path, "stats": manifest["stats"]}


def main() -> int:
    # Support both standalone `--help` (without Blender) and Blender `-- <args>`
    if "--" in sys.argv:
        argv = sys.argv[sys.argv.index("--") + 1 :]
    else:
        argv = sys.argv[1:]

    args = parse_args(argv)

    try:
        import bpy  # noqa: F401
    except ImportError:
        print(
            json.dumps(
                {
                    "status": "error",
                    "error": "Must be executed inside Blender: blender -b <input.blend> --python-exit-code 1 -P scripts/prep_anatomy_glb.py -- ...",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1

    result = run_blender_prep(args)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
