#!/usr/bin/env python3
"""Blender 4.2+ EEVEE Next shader-level layer peeling & camera ray-cast anchor projector.

Run via Blender:
  blender -b scene.blend --python-exit-code 1 -P scripts/peel_and_project.py -- \
    --resolved-json output/resolved.json \
    --peel-meshes "Trapezius muscle.l,Trapezius muscle.r" \
    --peel-mode fade \
    --peel-start 15 --peel-end 45 \
    --frames 120 --output-json output/anchors.json
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply Blender 4.2+ shader-level layer peeling and project ray-cast-filtered 3D muscle anchors to 2D."
    )
    parser.add_argument(
        "--resolved-json",
        required=True,
        help="Path to JSON output from scripts/resolve_anatomy.py.",
    )
    parser.add_argument(
        "--peel-meshes",
        default="",
        help="Comma-separated superficial mesh names to peel/fade away to expose deep targets.",
    )
    parser.add_argument(
        "--peel-mode",
        default="fade",
        choices=["fade", "clip_plane", "none"],
        help="Layer peeling mode: fade (Blended alpha ramp) or clip_plane (shader-level Z cutaway).",
    )
    parser.add_argument("--peel-start", type=int, default=15, help="Frame where layer peel begins (default: 15).")
    parser.add_argument("--peel-end", type=int, default=45, help="Frame where layer peel completes (default: 45).")
    parser.add_argument("--frames", type=int, default=120, help="Total frames to project (default: 120).")
    parser.add_argument("--output-json", required=True, help="Output JSON path for per-frame 2D anchors.")
    parser.add_argument(
        "--save-blend",
        default=None,
        help="Optional path to save the modified .blend with animated peel shaders.",
    )
    return parser.parse_args(argv)


def apply_blended_fade(obj, start_frame: int, end_frame: int):
    """Apply Blender 4.2+ EEVEE Next Blended transparency fade (replaces legacy Alpha Blend)."""
    import bpy

    if not obj.data.materials:
        mat = bpy.data.materials.new(name=f"PeelFade_{obj.name}")
        mat.use_nodes = True
        obj.data.materials.append(mat)
    else:
        mat = obj.data.materials[0].copy()
        obj.data.materials[0] = mat

    # Blender 4.2+ EEVEE Next: use Blended render method to avoid dithered stippling
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = True

    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf and "Alpha" in bsdf.inputs:
        alpha_in = bsdf.inputs["Alpha"]
        alpha_in.default_value = 1.0
        alpha_in.keyframe_insert(data_path="default_value", frame=max(1, start_frame))
        alpha_in.default_value = 0.08
        alpha_in.keyframe_insert(data_path="default_value", frame=max(start_frame + 1, end_frame))


def apply_shader_clip_plane(obj, start_frame: int, end_frame: int):
    """Apply a Boolean-free shader-level clipping plane driven by an animated Empty controller."""
    import bpy
    from mathutils import Vector

    scene = bpy.context.scene
    ctrl = bpy.data.objects.get("PeelClipController")
    if ctrl is None:
        ctrl = bpy.data.objects.new("PeelClipController", None)
        scene.collection.objects.link(ctrl)

    # Compute Z bounds of target object to sweep clip plane cleanly
    zs = [(obj.matrix_world @ Vector(c)).z for c in obj.bound_box]
    z_min, z_max = min(zs), max(zs)
    ctrl.location = (0.0, 0.0, z_max + 0.05)
    ctrl.keyframe_insert(data_path="location", frame=max(1, start_frame))
    ctrl.location = (0.0, 0.0, z_min - 0.05)
    ctrl.keyframe_insert(data_path="location", frame=max(start_frame + 1, end_frame))

    mat = obj.data.materials[0].copy() if obj.data.materials else bpy.data.materials.new(f"Clip_{obj.name}")
    mat.use_nodes = True
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)

    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"

    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if not bsdf or "Alpha" not in bsdf.inputs:
        return

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    tex_coord.object = ctrl
    sep_xyz = nt.nodes.new("ShaderNodeSeparateXYZ")
    greater_than = nt.nodes.new("ShaderNodeMath")
    greater_than.operation = "LESS_THAN"
    greater_than.inputs[1].default_value = 0.0

    nt.links.new(tex_coord.outputs["Object"], sep_xyz.inputs["Vector"])
    nt.links.new(sep_xyz.outputs["Z"], greater_than.inputs[0])
    nt.links.new(greater_than.outputs["Value"], bsdf.inputs["Alpha"])


def representative_surface_point(obj):
    """Return a world-space vertex closest to the mesh centroid so the anchor lies on the surface."""
    from mathutils import Vector

    verts = obj.data.vertices
    if not verts:
        return obj.matrix_world.translation.copy()

    # Sample up to 500 vertices for fast O(1) centroid estimation on dense meshes
    step = max(1, len(verts) // 500)
    sampled = [obj.matrix_world @ verts[i].co for i in range(0, len(verts), step)]
    centroid = sum(sampled, Vector((0.0, 0.0, 0.0))) / len(sampled)
    best_pt = min(sampled, key=lambda p: (p - centroid).length_squared)
    return best_pt


def run_peel_and_project(args: argparse.Namespace) -> dict:
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    with open(args.resolved_json, "r", encoding="utf-8") as f:
        resolved = json.load(f)

    scene = bpy.context.scene
    cam = scene.camera
    if cam is None:
        raise RuntimeError("No active camera found in scene. Run render_scene.py or configure a camera first.")

    # Map mesh_name -> human-readable label metadata
    mesh_to_meta = {}
    for s in resolved.get("structures", []):
        lat_tag = ""
        if s.get("laterality") == "left":
            lat_tag = " (L)"
        elif s.get("laterality") == "right":
            lat_tag = " (R)"
        label = f"{s['english_name']}{lat_tag}"
        for mname in s.get("meshes", []):
            mlabel = label
            if not lat_tag:  # bilateral structure: tag each mesh by its .l/.r suffix so labels differ
                suffix = mname.strip().lower()[-2:]
                if suffix == ".l":
                    mlabel = f"{s['english_name']} (L)"
                elif suffix == ".r":
                    mlabel = f"{s['english_name']} (R)"
            mesh_to_meta[mname.strip().lower()] = {
                "label": mlabel,
                "ta2_id": s.get("ta2_id"),
                "latin_name": s.get("latin_name"),
                "layer": s.get("layer"),
            }

    # Apply requested layer peeling
    peel_names = {p.strip().lower() for p in args.peel_meshes.split(",") if p.strip()}
    peeled_objs = []
    if args.peel_mode != "none" and peel_names:
        for obj in bpy.data.objects:
            if obj.type != "MESH":
                continue
            low = obj.name.strip().lower()
            if low in peel_names or any(p in low for p in peel_names):
                if args.peel_mode == "fade":
                    apply_blended_fade(obj, args.peel_start, args.peel_end)
                elif args.peel_mode == "clip_plane":
                    apply_shader_clip_plane(obj, args.peel_start, args.peel_end)
                peeled_objs.append(obj.name)

    target_objs = []
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        low = obj.name.strip().lower()
        if low in mesh_to_meta:
            target_objs.append((obj, mesh_to_meta[low]))

    scale = scene.render.resolution_percentage / 100.0
    res_x = int(scene.render.resolution_x * scale)
    res_y = int(scene.render.resolution_y * scale)

    depsgraph = bpy.context.evaluated_depsgraph_get()
    frames_data = {}

    for frame in range(1, args.frames + 1):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        cam_loc = cam.matrix_world.translation.copy()

        frame_anchors = []
        for obj, meta in target_objs:
            pt_world = representative_surface_point(obj)
            ndc = world_to_camera_view(scene, cam, pt_world)
            in_frustum = (0.0 <= ndc.x <= 1.0) and (0.0 <= ndc.y <= 1.0) and (ndc.z > 0.0)

            occluded = True
            if in_frustum:
                vec = pt_world - cam_loc
                dist = vec.length
                direction = vec.normalized()
                hit, hit_loc, _normal, _idx, hit_obj, _mat = scene.ray_cast(
                    depsgraph, cam_loc, direction, distance=max(dist + 0.02, 0.05)
                )
                if not hit or hit_obj == obj:
                    occluded = False
                elif hit_obj and hit_obj.name in peeled_objs and frame >= args.peel_end:
                    # Peeled superficial layer is now transparent
                    occluded = False
                elif (hit_loc - pt_world).length < 0.015:
                    occluded = False

            px_x = round(ndc.x * res_x, 2)
            px_y = round((1.0 - ndc.y) * res_y, 2)  # Top-left origin for 2D image compositing
            frame_anchors.append(
                {
                    "mesh_name": obj.name,
                    "label": meta["label"],
                    "ta2_id": meta["ta2_id"],
                    "x": px_x,
                    "y": px_y,
                    "depth": round(float(ndc.z), 4),
                    "visible": bool(in_frustum and not occluded),
                }
            )

        frames_data[str(frame)] = frame_anchors

    if args.save_blend:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(args.save_blend))

    out_payload = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "resolution": [res_x, res_y],
        "total_frames": args.frames,
        "peel_mode": args.peel_mode,
        "peeled_meshes": sorted(peeled_objs),
        "frames": frames_data,
    }
    out_path = os.path.abspath(args.output_json)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out_payload, f, indent=2)

    return {"status": "ok", "output_json": out_path, "peeled_count": len(peeled_objs), "frames": args.frames}


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    args = parse_args(argv)
    try:
        import bpy  # noqa: F401
    except ImportError:
        print(
            json.dumps(
                {
                    "status": "error",
                    "error": "Run inside Blender: blender -b scene.blend --python-exit-code 1 -P scripts/peel_and_project.py -- ...",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1

    res = run_peel_and_project(args)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
