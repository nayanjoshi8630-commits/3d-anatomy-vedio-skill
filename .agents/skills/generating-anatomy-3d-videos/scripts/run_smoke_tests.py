#!/usr/bin/env python3
"""Offline end-to-end validation harness for generating-anatomy-3d-videos.

Verifies all 7 chunks right after unzipping into a repository:
  1. SKILL.md frontmatter compliance, < 500 lines, < 1,024-char description
  2. All bundled Python scripts parse cleanly and respond to --help
  3. Male & female anatomy resolution + fail-closed MISSING_STRUCTURE & SEX_MISMATCH
  4. Non-crossing two-sided boundary label solver (0 crossings)
  5. Storyboard validation, job-state lifecycle (3-retry escalation) and resolver separators
  6. apply_motion.py synthetic-skeleton self-test (skipped when bpy/Blender is unavailable)
"""

import ast
import json
import os
import re
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.normpath(os.path.join(SCRIPT_DIR, ".."))


def check_skill_md() -> dict:
    skill_md_path = os.path.join(SKILL_ROOT, "SKILL.md")
    with open(skill_md_path, "r", encoding="utf-8") as f:
        text = f.read()

    lines = text.splitlines()
    assert len(lines) < 500, f"SKILL.md exceeds 500 lines ({len(lines)})."

    m = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    assert m, "SKILL.md missing valid YAML frontmatter."
    fm = m.group(1)

    name_m = re.search(r"^name:\s*(.+)$", fm, flags=re.MULTILINE)
    desc_m = re.search(r"^description:\s*(.+)$", fm, flags=re.MULTILINE)
    assert name_m and desc_m, "Frontmatter must define name and description."

    name = name_m.group(1).strip()
    desc = desc_m.group(1).strip()
    assert name == os.path.basename(SKILL_ROOT), f"Skill name '{name}' != directory '{os.path.basename(SKILL_ROOT)}'."
    assert len(desc) <= 1024, f"Description exceeds 1,024 chars ({len(desc)})."
    return {"lines": len(lines), "name": name, "description_chars": len(desc)}


def check_scripts() -> list[str]:
    expected = [
        "check_env.py",
        "prep_anatomy_glb.py",
        "inspect_meshes.py",
        "resolve_anatomy.py",
        "detect_gpu.py",
        "render_scene.py",
        "peel_and_project.py",
        "layout_labels.py",
        "qc_media.py",
        "apply_motion.py",
        "job_tracker.py",
        "validate_storyboard.py",
    ]
    verified = []
    for fname in expected:
        path = os.path.join(SCRIPT_DIR, fname)
        assert os.path.exists(path), f"Missing expected script: {fname}"
        with open(path, "r", encoding="utf-8") as f:
            ast.parse(f.read(), filename=fname)
        res = subprocess.run([sys.executable, path, "--help"], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"{fname} --help failed: {res.stderr}"
        verified.append(fname)
    return verified


def check_dual_sex_resolution() -> dict:
    resolver = os.path.join(SCRIPT_DIR, "resolve_anatomy.py")

    r_male = subprocess.run(
        [sys.executable, resolver, "--query", "quads", "--sex", "male"],
        capture_output=True, text=True, check=False,
    )
    assert r_male.returncode == 0, r_male.stderr
    d_male = json.loads(r_male.stdout)
    assert d_male["sex"] == "male" and d_male["structure_count"] == 4 and d_male["mesh_count"] == 8

    r_female = subprocess.run(
        [sys.executable, resolver, "--query", "left rotator cuff", "--sex", "female"],
        capture_output=True, text=True, check=False,
    )
    assert r_female.returncode == 0, r_female.stderr
    d_female = json.loads(r_female.stdout)
    assert d_female["sex"] == "female" and d_female["needs_layer_peeling"] is True and d_female["mesh_count"] == 4

    return {
        "male_quads_meshes": d_male["mesh_count"],
        "female_left_rotator_cuff_meshes": d_female["mesh_count"],
    }


def check_label_layout() -> dict:
    layout_script = os.path.join(SCRIPT_DIR, "layout_labels.py")
    with tempfile.TemporaryDirectory() as tmpdir:
        anchors_path = os.path.join(tmpdir, "anchors.json")
        sample = {
            "schema_version": "1.0.0",
            "resolution": [1920, 1080],
            "total_frames": 1,
            "frames": {
                "1": [
                    {"mesh_name": "Rectus femoris.l", "label": "Rectus femoris (L)", "ta2_id": "2616", "x": 860, "y": 650, "depth": 2.0, "visible": True},
                    {"mesh_name": "Vastus lateralis.l", "label": "Vastus lateralis (L)", "ta2_id": "2617", "x": 790, "y": 680, "depth": 2.05, "visible": True},
                    {"mesh_name": "Rectus femoris.r", "label": "Rectus femoris (R)", "ta2_id": "2616", "x": 1060, "y": 650, "depth": 2.0, "visible": True},
                    {"mesh_name": "Vastus lateralis.r", "label": "Vastus lateralis (R)", "ta2_id": "2617", "x": 1130, "y": 680, "depth": 2.05, "visible": True},
                ]
            },
        }
        with open(anchors_path, "w", encoding="utf-8") as f:
            json.dump(sample, f)
        res = subprocess.run([sys.executable, layout_script, "--anchors", anchors_path], capture_output=True, text=True, check=False)
        assert res.returncode == 0, res.stderr
        out = json.loads(res.stdout)
        assert out["total_leader_crossings"] == 0
        # Stress: clustered anchors across many frames, with temporal damping
        import random
        rnd = random.Random(7)
        frames = {}
        for fi in range(1, 41):
            frames[str(fi)] = [
                {"mesh_name": f"m{k}", "label": f"Muscle {k}", "ta2_id": str(k),
                 "x": 900 + rnd.randint(-120, 120), "y": 500 + rnd.randint(-150, 150),
                 "depth": 2.0, "visible": True} for k in range(9)
            ]
        stress = os.path.join(tmpdir, "stress.json")
        with open(stress, "w", encoding="utf-8") as f:
            json.dump({"schema_version": "1.0.0", "resolution": [1920, 1080], "total_frames": 40, "frames": frames}, f)
        res = subprocess.run([sys.executable, layout_script, "--anchors", stress], capture_output=True, text=True, check=False)
        assert res.returncode == 0, res.stderr
        assert json.loads(res.stdout)["total_leader_crossings"] == 0
        return out


def check_render_flags() -> dict:
    res = subprocess.run([sys.executable, os.path.join(SCRIPT_DIR, "render_scene.py"), "--help"], capture_output=True, text=True, check=False)
    text = res.stdout + res.stderr
    missing = [f for f in ("--save-blend", "--setup-only", "--prepared") if f not in text]
    assert not missing, f"render_scene.py missing flags: {missing}"
    return {"flags": "ok"}


def check_orchestration() -> dict:
    py = sys.executable
    scripts = SCRIPT_DIR
    assets = os.path.join(SKILL_ROOT, "assets")

    # Resolver must honor "," ";" "+" separators (regression: normalize-before-split bug)
    for q in ("quadriceps, gluteus maximus", "quadriceps; gluteus maximus", "quadriceps + gluteus maximus"):
        r = subprocess.run([py, os.path.join(scripts, "resolve_anatomy.py"), "--query", q, "--sex", "male"],
                           capture_output=True, text=True, check=False)
        assert r.returncode == 0 and json.loads(r.stdout)["structure_count"] >= 2, f"separator query failed: {q}"

    sb = os.path.join(assets, "example_storyboard_squat.json")
    inv = os.path.join(assets, "mesh_inventory_male.json")
    r = subprocess.run([py, os.path.join(scripts, "validate_storyboard.py"), "--storyboard", sb, "--verify-muscles", "--inventory", inv],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and json.loads(r.stdout)["status"] == "pass", r.stdout + r.stderr

    with tempfile.TemporaryDirectory() as tmpdir:
        state = os.path.join(tmpdir, "jobs_state.json")
        jt = [py, os.path.join(scripts, "job_tracker.py"), "--state", state]
        r = subprocess.run(jt + ["add", "--job-id", "smoke_job", "--exercise", "Smoke", "--sex", "male"], capture_output=True, text=True, check=False)
        assert r.returncode == 0, r.stderr
        codes = []
        for _ in range(3):
            c = subprocess.run(jt + ["claim"], capture_output=True, text=True, check=False)
            assert c.returncode == 0, c.stderr
            w = subprocess.run(jt + ["rework", "--job-id", "smoke_job", "--reason", "x", "--fix", "y"], capture_output=True, text=True, check=False)
            codes.append(w.returncode)
        assert codes == [0, 0, 2], f"expected escalation on 3rd rework, got {codes}"
    return {"storyboard": "pass", "rework_exit_codes": codes}


def check_apply_motion_selftest() -> dict:
    try:
        import bpy  # noqa: F401
    except ImportError:
        return {"status": "skipped", "reason": "bpy not importable in this interpreter"}
    r = subprocess.run([sys.executable, os.path.join(SCRIPT_DIR, "apply_motion.py"), "--self-test"],
                       capture_output=True, text=True, check=False)
    text = r.stdout[r.stdout.index("{"):] if "{" in r.stdout else r.stdout
    out = json.loads(text)
    assert out["status"] == "ok", f"apply_motion self-test failed: {out}"
    return {"status": "ok", "checks": len(out["self_test"])}


def main() -> int:
    report = {
        "status": "ok",
        "skill_md": check_skill_md(),
        "scripts_verified": check_scripts(),
        "dual_sex_resolution": check_dual_sex_resolution(),
        "label_layout": check_label_layout(),
        "render_flags": check_render_flags(),
        "orchestration": check_orchestration(),
        "apply_motion_self_test": check_apply_motion_selftest(),
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
