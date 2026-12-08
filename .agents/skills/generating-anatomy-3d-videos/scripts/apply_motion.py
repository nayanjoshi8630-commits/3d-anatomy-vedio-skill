#!/usr/bin/env python3
"""Attach a skeletal motion clip (.bvh / .fbx / .glb) to a normalized anatomy atlas.

Deterministic retarget for exercise explainers (no pixel-level AI video):
  1. Import the anatomy atlas (.glb/.gltf/.blend, single sex) and the motion clip.
  2. Normalize the clip: scene fps (default 30), start at frame 1, integer-frame resample.
  3. Scale/place the clip's armature to the anatomy (height, feet on ground, body center).
  4. Bind every anatomy mesh to the armature and save a ready-to-render .blend.

The bundled atlases have no rig, so this script builds the binding itself:
  * rigid-bone (default when the atlas has >= 20 meshes, e.g. male Z-Anatomy): each mesh follows
    the nearest bone segment. If the clip rests in T-pose but the atlas is in anatomical pose, the
    upper arms are fitted down (--anatomy-arm-deg) for the nearest-bone search and the bind matrix,
    so arm muscles follow arm bones and the body takes the clip's pose at frame 1.
  * auto-weights (opt-in, experimental; needed for unsegmented atlases such as the 3-mesh female
    model): Blender automatic weights; no arm fit is possible in this mode.

Usage:
  blender -b --python-exit-code 1 -P scripts/apply_motion.py -- \
      --anatomy assets/male_musculature.glb --sex male \
      --motion raw/motion/squat.bvh --output-blend output/male_squat.blend
  python3 scripts/apply_motion.py --self-test      # needs `pip install bpy` or Blender
"""

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone

MOTION_EXTS = {".bvh", ".fbx", ".glb", ".gltf"}
ANATOMY_EXTS = {".glb", ".gltf", ".blend"}
RIGID_MIN_MESHES = 20


class MotionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Retarget a .bvh/.fbx/.glb skeletal motion clip onto a normalized anatomy atlas "
        "and save a ready-to-render .blend for scripts/render_scene.py."
    )
    p.add_argument("--anatomy", help="Normalized single-sex atlas (.glb, .gltf or .blend).")
    p.add_argument("--sex", choices=["male", "female"], help="Atlas sex; must match its manifest if present.")
    p.add_argument("--motion", help="Motion clip: .bvh, .fbx, .glb or .gltf (armature + action).")
    p.add_argument("--output-blend", help="Destination .blend with bound, animated anatomy.")
    p.add_argument(
        "--motion-source",
        choices=["mocap_library", "text_to_motion", "video_mocap"],
        default="mocap_library",
        help="Provenance label recorded in the output (matches storyboard motion_source.type).",
    )
    p.add_argument("--provider", default=None, help="Provider label (e.g., mesh2motion_cc0, cmu_mocap_bvh, mixamo).")
    p.add_argument("--clip-name", default=None, help="Substring of the action name to use when the file has several.")
    p.add_argument("--fps", type=int, default=30, help="Target scene fps (default: 30).")
    p.add_argument(
        "--source-fps",
        type=float,
        default=None,
        help="Declare the fps the imported .fbx/.glb action frames were authored at when they were NOT "
        "retimed to the scene fps on import (rescales keys to --fps). BVH is retimed automatically.",
    )
    p.add_argument(
        "--bind",
        choices=["auto", "rigid-bone", "auto-weights"],
        default="auto",
        help="Binding mode (default: auto = rigid-bone for >= 20 meshes, otherwise fail closed).",
    )
    p.add_argument(
        "--anatomy-arm-deg",
        type=float,
        default=12.0,
        help="Arm angle from vertical of the atlas's resting pose, used to fit a T-pose clip (default: 12).",
    )
    p.add_argument("--no-arm-fit", action="store_true", help="Skip the T-pose to anatomical-pose arm fit.")
    p.add_argument("--yaw-deg", type=float, default=0.0, help="Rotate the clip about Z if it faces the wrong way.")
    p.add_argument("--scale-multiplier", type=float, default=1.0, help="Extra uniform armature scale (default: 1.0).")
    p.add_argument("--max-seconds", type=float, default=0.0, help="Trim the clip to this duration (0 = keep all).")
    p.add_argument("--archive-dir", default="raw/motion", help="Copy the untouched clip here (default: raw/motion).")
    p.add_argument("--no-archive", action="store_true", help="Do not copy the source clip into --archive-dir.")
    p.add_argument("--self-test", action="store_true", help="Run a synthetic skeleton + dummy-body verification.")
    return p.parse_args(argv)


# ----------------------------------------------------------------------------------------------
# Bone-name helpers
# ----------------------------------------------------------------------------------------------
def _clean_bone_name(name: str) -> str:
    low = name.split(":")[-1].lower()
    for tok in ("left", "right", ".l", ".r", "_l", "_r", "-l", "-r"):
        low = low.replace(tok, "")
    for ch in (" ", "_", ".", "-"):
        low = low.replace(ch, "")
    if low[:1] in {"l", "r"} and low[1:] in {"humerus", "radius", "femur", "tibia", "foot", "hand", "clavicle"}:
        low = low[1:]
    return low


def is_upper_arm_bone(name: str) -> bool:
    return _clean_bone_name(name) in {"arm", "upperarm", "humerus", "armtwist"} or name.split(":")[-1].lower() in {
        "upper_arm.l",
        "upper_arm.r",
    }


# ----------------------------------------------------------------------------------------------
# Blender-side implementation
# ----------------------------------------------------------------------------------------------
def iter_fcurves(action) -> list:
    """FCurves for Blender <= 4.5 (action.fcurves) and 5.x (layers/strips/channelbags)."""
    try:
        curves = list(action.fcurves)
        if curves:
            return curves
    except Exception:  # noqa: BLE001 - removed in newer Blender
        pass
    out = []
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for cb in getattr(strip, "channelbags", []):
                out.extend(cb.fcurves)
    return out


def check_manifest_sex(path: str, sex: str) -> None:
    for cand in (path + ".manifest.json", os.path.splitext(path)[0] + ".glb.manifest.json"):
        if os.path.isfile(cand):
            with open(cand, "r", encoding="utf-8") as f:
                m = json.load(f)
            if m.get("sex") and m["sex"] != sex:
                raise MotionError(
                    "SEX_MISMATCH", f"--sex {sex} does not match atlas manifest sex '{m['sex']}' ({cand})."
                )
            return


def world_corners_center(obj):
    from mathutils import Vector

    pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return sum(pts, Vector()) / len(pts), pts


def import_anatomy(bpy, path: str) -> list:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=path)
    in_layer = set(bpy.context.view_layer.objects)
    meshes = [o for o in bpy.data.objects if o.type == "MESH" and o in in_layer]
    if not meshes:
        raise MotionError("NO_ANATOMY_MESHES", f"No mesh objects found in {path}.")
    for o in meshes:  # flatten any parents, keep world placement
        if o.parent is not None:
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
    bpy.context.view_layer.update()
    return meshes


def import_motion(bpy, path: str, fps: int, clip_name: str | None):
    ext = os.path.splitext(path)[1].lower()
    before = set(bpy.data.objects)
    if ext == ".bvh":
        bpy.ops.import_anim.bvh(
            filepath=path,
            axis_forward="-Z",  # BVH files are Y-up / +Z-forward; this lands Z-up facing -Y like glTF imports
            axis_up="Y",
            target="ARMATURE",
            global_scale=1.0,
            frame_start=1,
            use_fps_scale=True,
            update_scene_fps=False,
            update_scene_duration=False,
            rotate_mode="NATIVE",
        )
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=path)
    else:
        raise MotionError("UNSUPPORTED_MOTION_FORMAT", f"Unsupported motion extension '{ext}'.")
    new = [o for o in bpy.data.objects if o not in before]
    armatures = [o for o in new if o.type == "ARMATURE"]
    if not armatures:
        raise MotionError("NO_ARMATURE", f"No armature found in motion clip {path}.")
    arm = max(armatures, key=lambda a: len(a.data.bones))

    # Choose the action
    actions = [a for a in bpy.data.actions]
    if clip_name:
        actions = [a for a in actions if clip_name.lower() in a.name.lower()]
    cur = arm.animation_data.action if arm.animation_data else None
    if clip_name or cur is None:
        if not actions:
            raise MotionError("NO_ACTION", f"No animation action found in {path}" + (f" matching '{clip_name}'." if clip_name else "."))
        cur = max(actions, key=lambda a: a.frame_range[1] - a.frame_range[0])
    if arm.animation_data is None:
        arm.animation_data_create()
    arm.animation_data.action = cur
    try:  # Blender 5 slotted actions
        if getattr(arm.animation_data, "action_slot", None) is None and len(cur.slots):
            arm.animation_data.action_slot = cur.slots[0]
    except Exception:  # noqa: BLE001
        pass
    if not iter_fcurves(cur):
        raise MotionError("NO_ACTION", f"Action '{cur.name}' has no animation curves.")

    # Drop the clip's own character skin/helpers; keep only the armature
    mw = arm.matrix_world.copy()
    arm.parent = None
    arm.matrix_world = mw
    for o in new:
        if o is not arm:
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    return arm, cur


def retime_and_resample(bpy, arm, action, fps: int, source_fps: float | None, max_seconds: float) -> dict:
    curves = iter_fcurves(action)
    scale = (fps / source_fps) if source_fps and abs(source_fps - fps) > 1e-6 else 1.0
    start = min(k.co.x for c in curves for k in c.keyframe_points)
    for c in curves:
        for k in c.keyframe_points:
            for attr in ("co", "handle_left", "handle_right"):
                v = getattr(k, attr)
                v.x = 1.0 + (v.x - start) * scale
        c.update()
    end_f = max(k.co.x for c in curves for k in c.keyframe_points)
    last = int(math.floor(end_f + 1e-4))
    if max_seconds > 0:
        last = min(last, 1 + int(round(max_seconds * fps)))
    frames = list(range(1, last + 1))
    for c in curves:  # integer-frame resample (30 fps normalization)
        vals = [c.evaluate(f) for f in frames]
        c.keyframe_points.clear()
        c.keyframe_points.add(len(frames))
        for kp, f, v in zip(c.keyframe_points, frames, vals):
            kp.co = (f, v)
            kp.interpolation = "LINEAR"
        c.update()
    return {"frame_start": 1, "frame_end": last, "frames": len(frames), "fps": fps, "duration_s": round((last - 1) / fps, 3)}


def rest_world_points(arm) -> list:
    pts = []
    for b in arm.data.bones:
        pts.append(arm.matrix_world @ b.head_local)
        pts.append(arm.matrix_world @ b.tail_local)
    return pts


def place_armature(bpy, arm, meshes, yaw_deg: float, scale_mult: float) -> dict:
    from mathutils import Euler, Matrix, Vector

    # Anatomy bounds
    lo = Vector((1e9, 1e9, 1e9))
    hi = Vector((-1e9, -1e9, -1e9))
    for o in meshes:
        _, pts = world_corners_center(o)
        for p in pts:
            for i in range(3):
                lo[i] = min(lo[i], p[i])
                hi[i] = max(hi[i], p[i])
    anat_h = hi.z - lo.z
    anat_c = (lo + hi) * 0.5

    bpy.context.view_layer.update()
    pts = rest_world_points(arm)
    src_h = max(p.z for p in pts) - min(p.z for p in pts)
    if src_h < 1e-4:
        raise MotionError("DEGENERATE_SKELETON", "Motion armature has no vertical extent.")
    k = (anat_h / src_h) * scale_mult

    loc, rot, scl = arm.matrix_world.decompose()
    new_scale = Vector((scl.x * k, scl.y * k, scl.z * k))
    arm.matrix_world = Matrix.LocRotScale(loc, rot, new_scale)
    bpy.context.view_layer.update()

    pts = rest_world_points(arm)
    root = min((b for b in arm.data.bones if b.parent is None), key=lambda b: -(arm.matrix_world @ b.head_local).z)
    root_w = arm.matrix_world @ root.head_local
    dz = lo.z - min(p.z for p in pts)
    dx = anat_c.x - root_w.x
    dy = anat_c.y - root_w.y
    arm.matrix_world = Matrix.Translation((dx, dy, dz)) @ arm.matrix_world
    bpy.context.view_layer.update()
    if abs(yaw_deg) > 1e-6:
        pivot = Vector((anat_c.x, anat_c.y, 0.0))
        R = Matrix.Translation(pivot) @ Euler((0, 0, math.radians(yaw_deg))).to_matrix().to_4x4() @ Matrix.Translation(-pivot)
        arm.matrix_world = R @ arm.matrix_world
        bpy.context.view_layer.update()
    return {"anatomy_height_m": round(anat_h, 4), "source_height_m": round(src_h, 4), "scale_factor": round(k, 5)}


def clear_pose(arm) -> None:
    from mathutils import Matrix

    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)


def fit_arms(bpy, arm, arm_deg: float) -> dict:
    """Rotate T-pose upper arms down to the atlas's resting arm angle (pose only; rest is untouched)."""
    from mathutils import Vector

    bpy.context.view_layer.update()
    mw = arm.matrix_world
    todo = []
    for pb in arm.pose.bones:
        if not is_upper_arm_bone(pb.name):
            continue
        h = mw @ pb.head
        t = mw @ pb.tail
        d = (t - h)
        if d.length < 1e-6:
            continue
        d.normalize()
        if d.z < -0.8:  # already hanging
            continue
        lat = Vector((d.x, d.y, 0.0))
        if lat.length < 1e-6:
            continue
        lat.normalize()
        th = math.radians(arm_deg)
        target = (lat * math.sin(th) + Vector((0, 0, -math.cos(th)))).normalized()
        todo.append((pb, d.rotation_difference(target)))
    for pb, q in todo:
        m_w = arm.matrix_world @ pb.matrix
        new3 = q.to_matrix() @ m_w.to_3x3()
        new_m = new3.to_4x4()
        new_m.translation = m_w.translation
        pb.matrix = arm.matrix_world.inverted() @ new_m
    bpy.context.view_layer.update()
    return {"arm_bones_fitted": [pb.name for pb, _ in todo], "arm_deg": arm_deg}


def point_segment_dist(p, a, b) -> float:
    ab = b - a
    denom = ab.dot(ab)
    if denom < 1e-12:
        return (p - a).length
    t = max(0.0, min(1.0, (p - a).dot(ab) / denom))
    return (p - (a + ab * t)).length


def bind_rigid(bpy, arm, meshes, anat_h: float) -> dict:
    from mathutils import Matrix

    bones = [pb for pb in arm.pose.bones if arm.data.bones[pb.name].use_deform]
    if not bones:
        bones = list(arm.pose.bones)
    min_len = anat_h * 0.004
    segs = []
    mw = arm.matrix_world
    for pb in bones:
        a, b = mw @ pb.head, mw @ pb.tail
        if (b - a).length >= min_len:
            segs.append((pb.name, a, b))
    if not segs:
        raise MotionError("DEGENERATE_SKELETON", "No usable bone segments for binding.")

    groups: dict[str, list] = {}
    for o in meshes:
        c, _ = world_corners_center(o)
        name = min(segs, key=lambda s: point_segment_dist(c, s[1], s[2]))[0]
        groups.setdefault(name, []).append(o)

    # Blender's own bone-parent matrix per used bone (no assumptions about tail-relative parenting)
    parent_mat = {}
    for bname in groups:
        e = bpy.data.objects.new("_tmp_bind", None)
        bpy.context.scene.collection.objects.link(e)
        e.parent = arm
        e.parent_type = "BONE"
        e.parent_bone = bname
        e.matrix_parent_inverse = Matrix.Identity(4)
        bpy.context.view_layer.update()
        parent_mat[bname] = e.matrix_world.copy()
        bpy.data.objects.remove(e, do_unlink=True)

    for bname, objs in groups.items():
        inv = parent_mat[bname].inverted()
        for o in objs:
            m0 = o.matrix_world.copy()
            o.parent = arm
            o.parent_type = "BONE"
            o.parent_bone = bname
            o.matrix_parent_inverse = inv
            o.matrix_basis = m0
    bpy.context.view_layer.update()
    counts = {k: len(v) for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))}
    assignment = {o.name: b for b, objs in groups.items() for o in objs}
    return {"mode": "rigid-bone", "meshes_bound": len(meshes), "bones_used": len(groups), "per_bone": counts, "assignment": assignment}


def bind_auto_weights(bpy, arm, meshes) -> dict:
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    used = "ARMATURE_AUTO"
    try:
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    except RuntimeError as exc:
        try:
            bpy.ops.object.parent_set(type="ARMATURE_ENVELOPE")
            used = "ARMATURE_ENVELOPE"
        except RuntimeError:
            raise MotionError("AUTO_WEIGHTS_FAILED", f"Automatic weights failed: {exc}")
    weighted = set()
    for o in meshes:
        names = {vg.index: vg.name for vg in o.vertex_groups}
        for v in o.data.vertices:
            for g in v.groups:
                if g.weight > 1e-4:
                    weighted.add(names.get(g.group))
    unweighted = sorted(b.name for b in arm.data.bones if b.use_deform and b.name not in weighted)
    return {"mode": "auto-weights", "method": used, "meshes_bound": len(meshes), "bones_without_weights": unweighted}


def apply_motion(args) -> dict:
    import bpy

    warnings: list[str] = []
    if not (args.anatomy and args.sex and args.motion and args.output_blend):
        raise MotionError("MISSING_ARGS", "--anatomy, --sex, --motion and --output-blend are required.")
    for p in (args.anatomy, args.motion):
        if not os.path.isfile(p):
            raise MotionError("FILE_NOT_FOUND", f"File not found: {p}")
    if os.path.splitext(args.anatomy)[1].lower() not in ANATOMY_EXTS:
        raise MotionError("UNSUPPORTED_ANATOMY_FORMAT", "Anatomy must be .glb, .gltf or .blend.")
    if os.path.splitext(args.motion)[1].lower() not in MOTION_EXTS:
        raise MotionError("UNSUPPORTED_MOTION_FORMAT", "Motion must be .bvh, .fbx, .glb or .gltf.")
    check_manifest_sex(args.anatomy, args.sex)

    archived = None
    if not args.no_archive:
        os.makedirs(args.archive_dir, exist_ok=True)
        dest = os.path.join(args.archive_dir, os.path.basename(args.motion))
        if os.path.abspath(dest) != os.path.abspath(args.motion):
            shutil.copy2(args.motion, dest)
        archived = dest

    meshes = import_anatomy(bpy, args.anatomy)
    scene = bpy.context.scene
    scene.render.fps = args.fps
    scene.render.fps_base = 1.0

    if args.bind == "auto" and len(meshes) < RIGID_MIN_MESHES:
        raise MotionError(
            "UNSEGMENTED_ATLAS",
            f"Atlas has only {len(meshes)} meshes; rigid-bone binding would move the whole body as one piece. "
            "Re-run with --bind auto-weights (experimental) or use a per-muscle atlas.",
        )
    mode = "rigid-bone" if args.bind in {"auto", "rigid-bone"} else "auto-weights"

    arm, action = import_motion(bpy, args.motion, args.fps, args.clip_name)
    timing = retime_and_resample(bpy, arm, action, args.fps, args.source_fps, args.max_seconds)
    placement = place_armature(bpy, arm, meshes, args.yaw_deg, args.scale_multiplier)

    # Evaluate bind pose with the clip detached so frame data cannot influence binding
    saved_action = arm.animation_data.action
    saved_slot = getattr(arm.animation_data, "action_slot", None)
    arm.animation_data.action = None
    arm.data.pose_position = "POSE"
    clear_pose(arm)
    bpy.context.view_layer.update()

    fit = {"arm_bones_fitted": [], "arm_deg": args.anatomy_arm_deg, "skipped": True}
    if mode == "rigid-bone" and not args.no_arm_fit:
        fit = fit_arms(bpy, arm, args.anatomy_arm_deg)
        fit["skipped"] = False
        if not fit["arm_bones_fitted"]:
            warnings.append("ARM_FIT_NOT_APPLIED: no upper-arm bones found or arms already hang; check arm muscles at the test frame.")
    elif mode == "auto-weights":
        warnings.append("AUTO_WEIGHTS: no T-pose arm fit; clips authored from T-pose may offset the arms.")

    if mode == "rigid-bone":
        binding = bind_rigid(bpy, arm, meshes, placement["anatomy_height_m"])
    else:
        arm.data.pose_position = "REST"
        bpy.context.view_layer.update()
        binding = bind_auto_weights(bpy, arm, meshes)
        arm.data.pose_position = "POSE"

    clear_pose(arm)
    arm.animation_data.action = saved_action
    try:
        if saved_slot is not None:
            arm.animation_data.action_slot = saved_slot
    except Exception:  # noqa: BLE001
        pass

    scene.frame_start = timing["frame_start"]
    scene.frame_end = timing["frame_end"]
    scene.frame_set(1)
    meta = {
        "motion_source": args.motion_source,
        "provider": args.provider,
        "clip": os.path.basename(args.motion),
        "archived_copy": archived,
        "sex": args.sex,
        "armature": arm.name,
        "action": saved_action.name,
        "frames": timing["frames"],
        "fps": args.fps,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    scene["anatomy_motion"] = json.dumps(meta)
    out = os.path.abspath(args.output_blend)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)

    if binding.get("bones_without_weights"):
        warnings.append(
            "AUTO_WEIGHTS_UNWEIGHTED_BONES: Blender found no weights for "
            + ", ".join(binding["bones_without_weights"])
            + "; those body parts will not move. Inspect the test frame and prefer a per-muscle atlas."
        )
    binding_report = {k: v for k, v in binding.items() if k != "assignment"}
    result = {
        "status": "ok",
        "output_blend": out,
        "render_hint": f"--frames {timing['frames']} --fps {args.fps}",
        "motion": {**meta, **timing},
        "placement": placement,
        "rest_pose_fit": fit,
        "binding": binding_report,
        "warnings": warnings,
    }
    with open(out + ".motion.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    result["_assignment"] = binding.get("assignment")
    return result


# ----------------------------------------------------------------------------------------------
# Self-test (synthetic skeleton + dummy body; no downloads)
# ----------------------------------------------------------------------------------------------
def _write_synthetic_bvh(path: str) -> None:
    joints = [
        ("Hips", None), ("Spine", "Hips"), ("Chest", "Spine"), ("Neck", "Chest"), ("Head", "Neck"),
        ("LeftArm", "Chest"), ("LeftForeArm", "LeftArm"), ("LeftHand", "LeftForeArm"),
        ("RightArm", "Chest"), ("RightForeArm", "RightArm"), ("RightHand", "RightForeArm"),
        ("LeftUpLeg", "Hips"), ("LeftLeg", "LeftUpLeg"), ("LeftFoot", "LeftLeg"),
        ("RightUpLeg", "Hips"), ("RightLeg", "RightUpLeg"), ("RightFoot", "RightLeg"),
    ]
    off = {
        "Hips": (0, 0.95, 0), "Spine": (0, 0.10, 0), "Chest": (0, 0.20, 0), "Neck": (0, 0.22, 0), "Head": (0, 0.10, 0),
        "LeftArm": (0.20, 0.20, 0), "LeftForeArm": (0.30, 0, 0), "LeftHand": (0.26, 0, 0),
        "RightArm": (-0.20, 0.20, 0), "RightForeArm": (-0.30, 0, 0), "RightHand": (-0.26, 0, 0),
        "LeftUpLeg": (0.09, 0, 0), "LeftLeg": (0, -0.42, 0), "LeftFoot": (0, -0.42, 0),
        "RightUpLeg": (-0.09, 0, 0), "RightLeg": (0, -0.42, 0), "RightFoot": (0, -0.42, 0),
    }
    ends = {"Head": (0, 0.18, 0), "LeftHand": (0.08, 0, 0), "RightHand": (-0.08, 0, 0),
            "LeftFoot": (0, -0.06, 0.14), "RightFoot": (0, -0.06, 0.14)}
    kids: dict[str, list] = {}
    for j, par in joints:
        kids.setdefault(par, []).append(j)
    lines = ["HIERARCHY"]

    def emit(j, depth):
        pad = "  " * depth
        lines.append(f"{pad}{'ROOT' if depth == 0 else 'JOINT'} {j}")
        lines.append(pad + "{")
        lines.append(f"{pad}  OFFSET {off[j][0]} {off[j][1]} {off[j][2]}")
        if depth == 0:
            lines.append(f"{pad}  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation")
        else:
            lines.append(f"{pad}  CHANNELS 3 Zrotation Xrotation Yrotation")
        for c in kids.get(j, []):
            emit(c, depth + 1)
        if j in ends:
            lines.append(f"{pad}  End Site")
            lines.append(pad + "  {")
            lines.append(f"{pad}    OFFSET {ends[j][0]} {ends[j][1]} {ends[j][2]}")
            lines.append(pad + "  }")
        lines.append(pad + "}")

    emit("Hips", 0)
    n = 49  # 2 s at 24 fps -> exercises the 24 -> 30 fps retime
    lines += ["MOTION", f"Frames: {n}", f"Frame Time: {1/24:.7f}"]
    order = [j for j, _ in joints]
    for i in range(n):
        s = math.sin(math.pi * i / (n - 1))
        row = [0.0, 0.95 - 0.25 * s, 0.0, 0.0, 0.0, 0.0]  # hips
        for j in order[1:]:
            z = x = y = 0.0
            if j == "LeftArm":
                z = 60.0 * s
            if j in ("LeftUpLeg", "RightUpLeg"):
                x = -70.0 * s
            if j in ("LeftLeg", "RightLeg"):
                x = 80.0 * s
            row += [z, x, y]
        lines.append(" ".join(f"{v:.5f}" for v in row))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _build_dummy_anatomy(bpy, path: str) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)

    def cyl(name, r, depth, loc, rot_y=0.0):
        bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=depth, location=loc, rotation=(0, rot_y, 0), vertices=12)
        bpy.context.active_object.name = name

    def box(name, sc, loc):
        bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
        o = bpy.context.active_object
        o.scale = sc
        o.name = name

    box("Pelvis", (0.34, 0.2, 0.2), (0, 0, 0.98))
    box("Abdomen", (0.30, 0.18, 0.25), (0, 0, 1.17))
    box("Pectoralis major muscle", (0.36, 0.2, 0.28), (0, 0, 1.40))
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.11, location=(0, 0, 1.66))
    bpy.context.active_object.name = "Head"
    th = math.radians(12)
    for sfx, sx in ((".l", 1), (".r", -1)):
        cyl(f"Quadriceps femoris{sfx}", 0.075, 0.42, (0.09 * sx, 0, 0.74))
        cyl(f"Gastrocnemius{sfx}", 0.055, 0.42, (0.09 * sx, 0, 0.31))
        sh = (0.20 * sx, 0, 1.50)
        d = (math.sin(th) * sx, 0, -math.cos(th))
        cyl(f"Biceps brachii muscle{sfx}", 0.045, 0.30, (sh[0] + d[0] * 0.15, 0, sh[2] + d[2] * 0.15), rot_y=-th * sx)
        cyl(f"Brachioradialis muscle{sfx}", 0.035, 0.26, (sh[0] + d[0] * 0.43, 0, sh[2] + d[2] * 0.43), rot_y=-th * sx)
    # Pad to the rigid-bone threshold with small named blocks along the spine
    for i in range(RIGID_MIN_MESHES):
        box(f"Erector spinae segment {i}", (0.05, 0.05, 0.05), (0, 0.1, 1.0 + 0.03 * i))
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", export_apply=True)


def self_test() -> dict:
    import bpy
    from mathutils import Vector

    with tempfile.TemporaryDirectory() as tmp:
        glb = os.path.join(tmp, "dummy_male.glb")
        bvh = os.path.join(tmp, "squat.bvh")
        _build_dummy_anatomy(bpy, glb)
        _write_synthetic_bvh(bvh)
        with open(glb + ".manifest.json", "w", encoding="utf-8") as f:
            json.dump({"sex": "male"}, f)
        ns = parse_args(
            ["--anatomy", glb, "--sex", "male", "--motion", bvh, "--output-blend", os.path.join(tmp, "out.blend"), "--no-archive"]
        )
        res = apply_motion(ns)
        assign = res["_assignment"]
        scene = bpy.context.scene

        def pos(name, frame):
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            c, _ = world_corners_center(bpy.data.objects[name])
            return c

        mid = (res["motion"]["frames"] // 2) + 1
        checks = {}
        checks["fps_retimed_24_to_30"] = res["motion"]["frames"] in range(60, 63)
        checks["thigh_l_bound_left_leg"] = "Left" in assign["Quadriceps femoris.l"] and "UpLeg" in assign["Quadriceps femoris.l"]
        checks["thigh_r_bound_right_leg"] = "Right" in assign["Quadriceps femoris.r"] and "UpLeg" in assign["Quadriceps femoris.r"]
        checks["biceps_l_bound_left_arm"] = assign["Biceps brachii muscle.l"].startswith("Left") and "Arm" in assign["Biceps brachii muscle.l"]
        checks["forearm_bound_forearm"] = "ForeArm" in assign["Brachioradialis muscle.l"]
        # Arm fit: at frame 1 the clip is in T-pose, so the upper-arm mesh must be ~horizontal from the shoulder
        b1 = pos("Biceps brachii muscle.l", 1)
        pec1 = pos("Pectoralis major muscle", 1)
        checks["arm_takes_clip_pose_at_frame1"] = abs(b1.z - pec1.z) < 0.15 and (b1.x - pec1.x) > 0.2
        # Left arm moves relative to the chest, right arm does not
        def rel(name, frame):
            return pos(name, frame) - pos("Pectoralis major muscle", frame)
        dl = (rel("Biceps brachii muscle.l", mid) - rel("Biceps brachii muscle.l", 1)).length
        dr = (rel("Biceps brachii muscle.r", mid) - rel("Biceps brachii muscle.r", 1)).length
        checks["left_arm_moves_right_arm_still"] = dl > 0.1 and dr < 0.03
        # Hips drop and thighs flex at the squat bottom
        pel_drop = pos("Pelvis", 1).z - pos("Pelvis", mid).z
        checks["pelvis_lowers"] = pel_drop > 0.15
        thigh_flex = (rel("Quadriceps femoris.l", mid) - rel("Quadriceps femoris.l", 1)).length
        checks["thigh_moves_relative_to_torso"] = thigh_flex > 0.1
        ok = all(checks.values())
        return {"status": "ok" if ok else "error", "self_test": checks, "motion": res["motion"], "binding": {k: v for k, v in res["binding"].items() if k != "per_bone"}}


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    args = parse_args(argv)
    try:
        import bpy  # noqa: F401
    except ImportError:
        if args.self_test:
            print(json.dumps({"status": "skipped", "reason": "bpy/Blender not available; install `pip install bpy` or run inside Blender."}, indent=2))
            return 0
        print(
            json.dumps(
                {
                    "status": "error",
                    "code": "NOT_IN_BLENDER",
                    "error": "Run inside Blender: blender -b --python-exit-code 1 -P scripts/apply_motion.py -- --anatomy ... --sex ... --motion ... --output-blend ...",
                },
                indent=2,
            )
        )
        return 2
    try:
        result = self_test() if args.self_test else apply_motion(args)
    except MotionError as exc:
        print(json.dumps({"status": "error", "code": exc.code, "error": exc.message}, indent=2))
        return 2
    result.pop("_assignment", None)
    print(json.dumps(result, indent=2))
    return 0 if result.get("status") == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
