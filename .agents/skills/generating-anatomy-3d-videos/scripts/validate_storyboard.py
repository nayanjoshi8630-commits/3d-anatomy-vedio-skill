#!/usr/bin/env python3
"""Validate an exercise explainer storyboard.json before invoking Blender/Remotion.

Checks:
  1. Required top-level fields, sex isolation, resolution, FPS, and motion_source contract
  2. Contiguous, strictly increasing phase frame ranges
  3. Optional deterministic TA2/FMA/UBERON muscle resolution via scripts/resolve_anatomy.py

Example:
  python3 scripts/validate_storyboard.py --storyboard output/male_squat_storyboard.json --verify-muscles
"""

import argparse
import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESOLVER_PATH = os.path.join(SCRIPT_DIR, "resolve_anatomy.py")

VALID_CAMERAS = {"orbit", "anterior", "posterior", "lateral_left", "lateral_right", "three_quarter", "zoom"}
VALID_PHASES = {"setup", "eccentric", "isometric", "concentric", "overview", "recap"}
VALID_MOTION_TYPES = {"mocap_library", "text_to_motion", "video_mocap", "static_turntable"}
VALID_RESOLUTIONS = {"1080p", "4k", "shorts_1080p", "preview_720p"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate phase-based exercise storyboard JSON and verify all referenced muscles."
    )
    parser.add_argument("--storyboard", required=True, help="Path to storyboard.json.")
    parser.add_argument(
        "--verify-muscles",
        action="store_true",
        help="Resolve every phase's primary & synergist muscles through scripts/resolve_anatomy.py.",
    )
    parser.add_argument(
        "--inventory",
        default=None,
        help="Optional Chunk 2 mesh_inventory_<sex>.json path to enforce strict fail-closed atlas checks.",
    )
    args = parser.parse_args()

    if not os.path.exists(args.storyboard):
        print(json.dumps({"status": "fail", "errors": [f"Storyboard not found: {args.storyboard}"]}, indent=2), file=sys.stderr)
        return 1

    with open(args.storyboard, "r", encoding="utf-8") as f:
        sb = json.load(f)

    errors = []
    for req in ("schema_version", "job_id", "exercise_name", "sex", "resolution", "fps", "motion_source", "phases"):
        if req not in sb:
            errors.append(f"Missing required field: '{req}'.")

    if sb.get("sex") not in {"male", "female"}:
        errors.append(f"Invalid sex: '{sb.get('sex')}' (must be 'male' or 'female').")
    if sb.get("resolution") not in VALID_RESOLUTIONS:
        errors.append(f"Invalid resolution: '{sb.get('resolution')}'.")
    if sb.get("fps") not in {24, 30, 60} or isinstance(sb.get("fps"), bool):
        errors.append(f"Invalid fps: {sb.get('fps')!r} (must be 24, 30 or 60).")

    ms = sb.get("motion_source", {})
    mtype = ms.get("type")
    if mtype not in VALID_MOTION_TYPES:
        errors.append(f"Invalid motion_source.type: '{mtype}'.")
    if mtype in {"mocap_library", "video_mocap"} and not ms.get("clip_path"):
        errors.append(f"motion_source.clip_path is required when type is '{mtype}'.")
    if mtype == "text_to_motion" and not ms.get("text_prompt"):
        errors.append("motion_source.text_prompt is required when type is 'text_to_motion'.")

    phases = sb.get("phases", [])
    if not isinstance(phases, list) or not phases:
        errors.append("phases must be a non-empty array.")

    all_muscles = set()
    prev_end = 0
    for idx, p in enumerate(phases):
        pname = p.get("phase_name")
        if pname not in VALID_PHASES:
            errors.append(f"Phase {idx}: invalid phase_name '{pname}'.")
        sf = p.get("start_frame", 0)
        ef = p.get("end_frame", 0)
        if sf < 1 or ef <= sf:
            errors.append(f"Phase {idx} ({pname}): invalid frame range {sf}..{ef}.")
        if prev_end and sf < prev_end:
            errors.append(f"Phase {idx} ({pname}): start_frame {sf} overlaps previous end_frame {prev_end}.")
        prev_end = ef

        if p.get("camera") not in VALID_CAMERAS:
            errors.append(f"Phase {idx} ({pname}): invalid camera '{p.get('camera')}'.")
        prim = p.get("primary_muscles", [])
        if not prim:
            errors.append(f"Phase {idx} ({pname}): primary_muscles must be non-empty.")
        for m in prim + p.get("synergist_muscles", []):
            all_muscles.add(m)

    resolved_summary = None
    if not errors and args.verify_muscles and os.path.exists(RESOLVER_PATH):
        query = ", ".join(sorted(all_muscles))
        cmd = [sys.executable, RESOLVER_PATH, "--query", query, "--sex", sb["sex"]]
        if args.inventory:
            cmd += ["--inventory", args.inventory]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            errors.append(f"Muscle resolution failed: {res.stderr.strip()}")
        else:
            resolved_summary = json.loads(res.stdout)

    report = {
        "status": "pass" if not errors else "fail",
        "job_id": sb.get("job_id"),
        "phase_count": len(phases),
        "total_frames": prev_end,
        "unique_muscle_terms": sorted(all_muscles),
        "needs_layer_peeling": resolved_summary.get("needs_layer_peeling") if resolved_summary else None,
        "errors": errors,
    }
    print(json.dumps(report, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
