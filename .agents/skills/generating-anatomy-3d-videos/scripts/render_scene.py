#!/usr/bin/env python3
"""Headless Blender 4.2-5.3 renderer for anatomically accurate 3D muscle videos.

Run via Blender (note strict left-to-right CLI flag order):
  blender -b --python-exit-code 1 -P scripts/render_scene.py -- \
    --input assets/male_musculature.glb \
    --resolved-json output/resolved.json \
    --camera orbit --frames 120 --fps 30 \
    --output-dir output/frames

Layer-peeled / labeled jobs use three stages so peel shaders survive rendering:
  1. ... --setup-only --save-blend output/scene.blend       (materials, lights, animated camera)
  2. blender -b output/scene.blend -P scripts/peel_and_project.py -- ... --save-blend output/scene_peeled.blend
  3. ... --input output/scene_peeled.blend --prepared --output-dir output/frames   (renders as-is)
"""

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone

RESOLUTION_PRESETS = {
    "1080p": (1920, 1080),
    "4k": (3840, 2160),
    "shorts_1080p": (1080, 1920),
    "preview_720p": (1280, 720),
}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render headless 3D anatomy PNG sequences with procedural tissue PBR and mathematical framing."
    )
    parser.add_argument("--input", required=True, help="Normalized .glb or .blend anatomy file (single sex).")
    parser.add_argument(
        "--resolved-json",
        default=None,
        help="Path to JSON output from scripts/resolve_anatomy.py (preferred over --target-meshes).",
    )
    parser.add_argument(
        "--target-meshes",
        default=None,
        help="Comma-separated exact mesh names to highlight if --resolved-json is not passed.",
    )
    parser.add_argument(
        "--camera",
        default="orbit",
        choices=["orbit", "anterior", "posterior", "lateral_left", "lateral_right", "three_quarter", "zoom"],
        help="Camera framing preset (default: orbit).",
    )
    parser.add_argument(
        "--engine",
        default="auto",
        choices=["auto", "eevee", "cycles"],
        help="Render engine: auto (EEVEE Next if available, else Cycles), eevee, or cycles.",
    )
    parser.add_argument(
        "--cycles-device",
        default="AUTO",
        choices=["AUTO", "OPTIX", "CUDA", "METAL", "HIP", "ONEAPI", "CPU"],
        help="Cycles compute device when using Cycles (default: AUTO with OptiX -> CUDA -> CPU fallback).",
    )
    parser.add_argument(
        "--resolution",
        default="1080p",
        choices=list(RESOLUTION_PRESETS.keys()),
        help="Output frame resolution preset (default: 1080p; use 4k for 2x yuv420p crisp red lines).",
    )
    parser.add_argument("--frames", type=int, default=120, help="Total frames to render (default: 120).")
    parser.add_argument("--fps", type=int, default=30, help="Frames per second (default: 30).")
    parser.add_argument(
        "--samples",
        type=int,
        default=32,
        help="Render samples (default: 32 for EEVEE / fast Cycles).",
    )
    parser.add_argument(
        "--backdrop",
        default="dark",
        choices=["dark", "white", "transparent"],
        help="Studio backdrop style (default: dark obsidian; diffuse bounce disabled on white cyclorama).",
    )
    parser.add_argument(
        "--test-frame",
        type=int,
        default=None,
        help="Render only a single heaviest frame index (1-based) to verify VRAM & framing before full batch.",
    )
    parser.add_argument("--output-dir", required=True, help="Directory for output PNG frames and render_manifest.json.")
    parser.add_argument(
        "--save-blend",
        default=None,
        help="Save the fully configured scene (materials, lighting, animated camera) to this .blend before rendering.",
    )
    parser.add_argument(
        "--setup-only",
        action="store_true",
        help="Configure and save the scene (requires --save-blend) without rendering any frames.",
    )
    parser.add_argument(
        "--prepared",
        action="store_true",
        help="Render a .blend saved by --save-blend (optionally peeled by peel_and_project.py) exactly as-is: "
        "no material reset, lighting or camera rebuild. Frame range comes from the scene.",
    )
    args = parser.parse_args(argv)
    if args.setup_only and not args.save_blend:
        parser.error("--setup-only requires --save-blend")
    if args.setup_only and args.prepared:
        parser.error("--setup-only and --prepared are mutually exclusive")
    return args


def load_target_meshes(args: argparse.Namespace) -> tuple[set[str], dict | None]:
    resolved_meta = None
    targets = set()
    if args.resolved_json:
        with open(args.resolved_json, "r", encoding="utf-8") as f:
            resolved_meta = json.load(f)
        for name in resolved_meta.get("target_meshes", []):
            targets.add(name.strip().lower())
    if args.target_meshes:
        for name in args.target_meshes.split(","):
            if name.strip():
                targets.add(name.strip().lower())
    return targets, resolved_meta


def configure_render_engine(scene, engine_choice: str, cycles_device: str, samples: int) -> dict:
    import bpy

    available_engines = {item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items}
    eevee_id = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in available_engines else "BLENDER_EEVEE"

    chosen_engine = eevee_id if engine_choice in {"auto", "eevee"} and eevee_id in available_engines else "CYCLES"
    scene.render.engine = chosen_engine

    active_device = "GPU_RASTER"
    if chosen_engine == "CYCLES":
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.refresh_devices()

        candidates = (
            ["OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"]
            if cycles_device == "AUTO"
            else ([cycles_device] if cycles_device != "CPU" else [])
        )
        enabled_gpu = False
        for backend in candidates:
            try:
                prefs.compute_device_type = backend
                prefs.refresh_devices()
                gpu_devs = [d for d in prefs.devices if d.type != "CPU"]
                if gpu_devs:
                    for d in prefs.devices:
                        d.use = d.type != "CPU"
                    scene.cycles.device = "GPU"
                    active_device = backend
                    enabled_gpu = True
                    break
            except Exception:
                continue

        if not enabled_gpu:
            scene.cycles.device = "CPU"
            active_device = "CPU"
    else:
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = samples

    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        try:
            scene.view_settings.view_transform = "Filmic"
        except Exception:
            pass
    scene.view_settings.exposure = 0.0
    return {"engine": chosen_engine, "device": active_device, "samples": samples}


def build_procedural_tissue_material(name: str, base_rgba: tuple, roughness_range: tuple, sss_weight: float, emission_rgba=None, emission_strength: float = 0.0):
    """Build UV-free Object-coordinate procedural PBR muscle material."""
    import bpy

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (600, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (250, 0)
    bsdf.inputs["Base Color"].default_value = base_rgba
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = sss_weight
    if "Subsurface Radius" in bsdf.inputs:
        bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.22, 0.15)
    if "Subsurface Scale" in bsdf.inputs:
        bsdf.inputs["Subsurface Scale"].default_value = 0.012
    if emission_rgba and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = emission_rgba
        bsdf.inputs["Emission Strength"].default_value = emission_strength

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-700, 0)

    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.location = (-500, 0)
    mapping.inputs["Scale"].default_value = (4.0, 4.0, 22.0)

    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-300, 0)
    noise.inputs["Scale"].default_value = 18.0
    noise.inputs["Detail"].default_value = 6.0
    noise.inputs["Roughness"].default_value = 0.55

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-50, 120)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (roughness_range[0], roughness_range[0], roughness_range[0], 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (roughness_range[1], roughness_range[1], roughness_range[1], 1.0)

    bump = nt.nodes.new("ShaderNodeBump")
    bump.location = (-50, -140)
    bump.inputs["Strength"].default_value = 0.18
    bump.inputs["Distance"].default_value = 0.002

    nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Roughness"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def setup_studio_lighting_and_backdrop(scene, backdrop_mode: str, body_center, body_height: float):
    import bpy
    from mathutils import Vector

    world = scene.world or bpy.data.worlds.new("AnatomyWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")

    if backdrop_mode == "transparent":
        scene.render.film_transparent = True
        if bg:
            bg.inputs["Color"].default_value = (0.04, 0.045, 0.055, 1.0)
            bg.inputs["Strength"].default_value = 0.35
    elif backdrop_mode == "white":
        scene.render.film_transparent = False
        if bg:
            bg.inputs["Color"].default_value = (0.94, 0.94, 0.94, 1.0)
            bg.inputs["Strength"].default_value = 0.25
        bpy.ops.mesh.primitive_plane_add(size=body_height * 8.0, location=(0.0, body_height * 2.5, body_center.z))
        plane = bpy.context.active_object
        plane.name = "StudioBackdrop"
        plane.rotation_euler = (math.radians(90), 0.0, 0.0)
        plane.visible_diffuse = False
        mat = bpy.data.materials.new("StudioWhiteMat")
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (0.95, 0.95, 0.95, 1.0)
        bsdf.inputs["Roughness"].default_value = 1.0
        plane.data.materials.append(mat)
    else:
        scene.render.film_transparent = False
        if bg:
            bg.inputs["Color"].default_value = (0.012, 0.014, 0.018, 1.0)
            bg.inputs["Strength"].default_value = 0.4

    light_specs = [
        ("KeyLight", (2.2, -2.6, body_center.z + 0.9), 260.0, 1.6, (1.0, 0.96, 0.92)),
        ("FillLight", (-2.4, -1.8, body_center.z + 0.2), 110.0, 2.2, (0.86, 0.92, 1.0)),
        ("RimLight", (0.2, 2.6, body_center.z + 1.1), 180.0, 1.4, (0.95, 0.97, 1.0)),
    ]
    for lname, loc, energy, size, color in light_specs:
        ldata = bpy.data.lights.new(name=lname, type="AREA")
        ldata.energy = energy
        ldata.size = size
        ldata.color = color
        lobj = bpy.data.objects.new(name=lname, object_data=ldata)
        scene.collection.objects.link(lobj)
        lobj.location = loc
        direction = Vector(body_center) - lobj.location
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def compute_world_bounds(objs):
    from mathutils import Vector

    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    for obj in objs:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            min_v.x = min(min_v.x, wc.x)
            min_v.y = min(min_v.y, wc.y)
            min_v.z = min(min_v.z, wc.z)
            max_v.x = max(max_v.x, wc.x)
            max_v.y = max(max_v.y, wc.y)
            max_v.z = max(max_v.z, wc.z)
    center = (min_v + max_v) * 0.5
    size = max_v - min_v
    radius = max(size.length * 0.5, 0.08)
    return min_v, max_v, center, size, radius


def setup_camera_rig(scene, preset: str, focus_center, focus_radius: float, frames: int):
    import bpy
    from mathutils import Vector

    cam_data = bpy.data.cameras.new("AnatomyCamera")
    cam_data.lens = 50.0
    cam_data.clip_start = 0.05
    cam_data.clip_end = 100.0
    cam_obj = bpy.data.objects.new("AnatomyCamera", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    fov = cam_data.angle_y if scene.render.resolution_y > scene.render.resolution_x else cam_data.angle_x
    dist = (focus_radius / max(math.sin(fov * 0.5), 0.15)) * 1.28

    pivot = bpy.data.objects.new("CameraPivot", None)
    pivot.location = focus_center
    scene.collection.objects.link(pivot)

    angle_map = {
        "orbit": (0.0, 360.0),
        "anterior": (0.0, 0.0),
        "posterior": (180.0, 180.0),
        "lateral_left": (90.0, 90.0),
        "lateral_right": (-90.0, -90.0),
        "three_quarter": (-35.0, 35.0),
        "zoom": (-15.0, 15.0),
    }
    start_deg, end_deg = angle_map.get(preset, (0.0, 360.0))

    cam_obj.parent = pivot
    cam_obj.location = Vector((0.0, -dist, 0.05 * focus_radius))
    look_dir = Vector((0.0, 0.0, 0.0)) - cam_obj.location
    cam_obj.rotation_euler = look_dir.to_track_quat("-Z", "Y").to_euler()

    pivot.rotation_euler = (0.0, 0.0, math.radians(start_deg))
    pivot.keyframe_insert(data_path="rotation_euler", frame=1)
    pivot.rotation_euler = (0.0, 0.0, math.radians(end_deg))
    pivot.keyframe_insert(data_path="rotation_euler", frame=max(frames, 2))

    if preset == "zoom":
        cam_obj.location = Vector((0.0, -dist * 1.35, 0.06 * focus_radius))
        cam_obj.keyframe_insert(data_path="location", frame=1)
        cam_obj.location = Vector((0.0, -dist * 0.78, 0.03 * focus_radius))
        cam_obj.keyframe_insert(data_path="location", frame=max(frames, 2))

    return cam_obj, dist


def render_prepared(args: argparse.Namespace, bpy, in_path: str, meshes: list) -> dict:
    """Render an already-configured scene without touching materials, lights or camera."""
    scene = bpy.context.scene
    if os.path.splitext(in_path)[1].lower() != ".blend":
        raise ValueError("--prepared requires a .blend saved by --save-blend.")
    if scene.camera is None:
        raise RuntimeError("--prepared scene has no camera; build it first with --setup-only --save-blend.")
    engine_info = configure_render_engine(scene, args.engine, args.cycles_device, args.samples)
    out_dir = os.path.abspath(args.output_dir)
    os.makedirs(out_dir, exist_ok=True)
    total_frames = scene.frame_end - scene.frame_start + 1
    if args.test_frame is not None:
        scene.frame_set(args.test_frame)
        scene.render.filepath = os.path.join(out_dir, f"test_frame_{args.test_frame:04d}.png")
        bpy.ops.render.render(write_still=True)
        rendered_mode = "single_test_frame"
    else:
        scene.render.filepath = os.path.join(out_dir, "frame_")
        bpy.ops.render.render(animation=True)
        rendered_mode = "animation_sequence"
    highlighted = sorted(
        o.name for o in meshes if any(m is not None and m.name.startswith("HighlightMusclePBR") for m in o.data.materials)
    )
    manifest = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": rendered_mode,
        "prepared_scene": True,
        "input_asset": os.path.basename(in_path),
        "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "fps": scene.render.fps,
        "frames": 1 if args.test_frame is not None else total_frames,
        "camera_preset": "prepared",
        "engine": engine_info,
        "highlighted_meshes": highlighted,
        "output_dir": out_dir,
    }
    manifest_path = os.path.join(out_dir, "render_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return {"status": "ok", "manifest": manifest_path, "summary": manifest}


def run_render(args: argparse.Namespace) -> dict:
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)

    in_path = os.path.abspath(args.input)
    ext = os.path.splitext(in_path)[1].lower()
    if ext in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=in_path)
    elif ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=in_path)
    else:
        raise ValueError(f"Unsupported anatomy file extension: {ext}")

    bpy.context.view_layer.update()

    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("No mesh objects loaded from input anatomy file.")

    if args.prepared:
        return render_prepared(args, bpy, in_path, meshes)

    targets_lower, resolved_meta = load_target_meshes(args)

    base_muscle_mat = build_procedural_tissue_material(
        "NeutralMusclePBR",
        base_rgba=(0.30, 0.16, 0.16, 1.0),
        roughness_range=(0.52, 0.74),
        sss_weight=0.10,
    )
    highlight_muscle_mat = build_procedural_tissue_material(
        "HighlightMusclePBR",
        base_rgba=(0.76, 0.11, 0.12, 1.0),
        roughness_range=(0.28, 0.46),
        sss_weight=0.22,
        emission_rgba=(0.85, 0.10, 0.12, 1.0),
        emission_strength=0.35,
    )

    highlighted_objs = []
    for obj in meshes:
        obj.data.materials.clear()
        low = obj.name.strip().lower()
        if targets_lower and (low in targets_lower or any(t in low for t in targets_lower)):
            obj.data.materials.append(highlight_muscle_mat)
            highlighted_objs.append(obj)
        else:
            obj.data.materials.append(base_muscle_mat)

    if targets_lower and not highlighted_objs:
        raise RuntimeError(
            f"None of the requested target meshes matched objects in {os.path.basename(in_path)}."
        )

    scene = bpy.context.scene
    res_x, res_y = RESOLUTION_PRESETS[args.resolution]
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.fps = args.fps
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA" if args.backdrop == "transparent" else "RGB"
    scene.render.image_settings.color_depth = "8"

    engine_info = configure_render_engine(scene, args.engine, args.cycles_device, args.samples)

    _, _, body_center, body_size, _ = compute_world_bounds(meshes)
    focus_objs = highlighted_objs if (highlighted_objs and args.camera == "zoom") else meshes
    _, _, focus_center, _, focus_radius = compute_world_bounds(focus_objs)

    setup_studio_lighting_and_backdrop(scene, args.backdrop, body_center, max(body_size.z, 1.0))
    _, cam_dist = setup_camera_rig(scene, args.camera, focus_center, focus_radius, args.frames)

    out_dir = os.path.abspath(args.output_dir)
    os.makedirs(out_dir, exist_ok=True)
    scene.render.filepath = os.path.join(out_dir, "frame_")
    scene.frame_start = 1
    scene.frame_end = args.frames

    if args.save_blend:
        saved = os.path.abspath(args.save_blend)
        os.makedirs(os.path.dirname(saved), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=saved, compress=True)
        if args.setup_only:
            return {
                "status": "ok",
                "mode": "setup_only",
                "scene_blend": saved,
                "frames": args.frames,
                "highlighted_meshes": sorted(o.name for o in highlighted_objs),
                "next": "blender -b <scene.blend> -P scripts/peel_and_project.py -- ... then render with --prepared",
            }

    if args.test_frame is not None:
        scene.frame_set(args.test_frame)
        scene.render.filepath = os.path.join(out_dir, f"test_frame_{args.test_frame:04d}.png")
        bpy.ops.render.render(write_still=True)
        rendered_mode = "single_test_frame"
    else:
        scene.frame_start = 1
        scene.frame_end = args.frames
        bpy.ops.render.render(animation=True)
        rendered_mode = "animation_sequence"

    manifest = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": rendered_mode,
        "input_asset": os.path.basename(in_path),
        "resolution": [res_x, res_y],
        "fps": args.fps,
        "frames": 1 if args.test_frame is not None else args.frames,
        "camera_preset": args.camera,
        "camera_distance_m": round(cam_dist, 4),
        "backdrop": args.backdrop,
        "engine": engine_info,
        "highlighted_meshes": sorted([o.name for o in highlighted_objs]),
        "resolved_sex": resolved_meta.get("sex") if resolved_meta else None,
        "output_dir": out_dir,
    }
    manifest_path = os.path.join(out_dir, "render_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return {"status": "ok", "manifest": manifest_path, "summary": manifest}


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
                    "error": "Run inside Blender: blender -b --python-exit-code 1 -P scripts/render_scene.py -- ...",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1

    res = run_render(args)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
