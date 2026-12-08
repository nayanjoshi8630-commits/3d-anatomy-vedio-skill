#!/usr/bin/env python3
"""Deterministic state tracker for batch 3D anatomy exercise video jobs.

Tracks every exercise job across:
  incomplete -> in_progress -> rework (capped at max_retries) -> completed | escalated

Examples:
  python3 scripts/job_tracker.py --state output/jobs_state.json add --job-id male_squat --exercise "Barbell Back Squat" --sex male
  python3 scripts/job_tracker.py --state output/jobs_state.json claim
  python3 scripts/job_tracker.py --state output/jobs_state.json rework --job-id male_squat --reason "Left vastus lateralis occluded at mid-frame"
  python3 scripts/job_tracker.py --state output/jobs_state.json pass --job-id male_squat --output-mp4 output/male_squat.mp4
  python3 scripts/job_tracker.py --state output/jobs_state.json summary
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state(path: str) -> dict:
    if not os.path.exists(path):
        return {"schema_version": "1.0.0", "updated_at_utc": utc_now(), "jobs": {}}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(path: str, state: dict) -> None:
    state["updated_at_utc"] = utc_now()
    abs_path = os.path.abspath(path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    tmp_path = f"{abs_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp_path, abs_path)


def cmd_add(args: argparse.Namespace, state: dict) -> tuple[int, dict]:
    if args.job_id in state["jobs"] and not args.overwrite:
        return 1, {"status": "error", "error": f"Job '{args.job_id}' already exists (use --overwrite to replace)."}

    job = {
        "job_id": args.job_id,
        "exercise": args.exercise,
        "sex": args.sex,
        "status": "incomplete",
        "attempts": 0,
        "max_retries": args.max_retries,
        "storyboard_path": args.storyboard,
        "output_mp4": None,
        "rework_history": [],
        "created_at_utc": utc_now(),
        "updated_at_utc": utc_now(),
    }
    state["jobs"][args.job_id] = job
    return 0, {"status": "ok", "job": job}


def cmd_claim(args: argparse.Namespace, state: dict) -> tuple[int, dict]:
    # Priority: rework jobs first (so feedback loops close quickly), then incomplete jobs
    candidates = [
        j for j in state["jobs"].values()
        if j["status"] in {"rework", "incomplete"}
    ]
    if not candidates:
        return 0, {"status": "empty", "job": None, "message": "No incomplete or rework jobs remaining."}

    candidates.sort(key=lambda j: (0 if j["status"] == "rework" else 1, j["created_at_utc"]))
    job = candidates[0]
    job["status"] = "in_progress"
    job["attempts"] += 1
    job["updated_at_utc"] = utc_now()
    return 0, {"status": "ok", "job": job}


def cmd_rework(args: argparse.Namespace, state: dict) -> tuple[int, dict]:
    job = state["jobs"].get(args.job_id)
    if not job:
        return 1, {"status": "error", "error": f"Unknown job_id '{args.job_id}'."}

    entry = {
        "attempt": job["attempts"],
        "reason": args.reason,
        "fix_instructions": args.fix or "",
        "recorded_at_utc": utc_now(),
    }
    job["rework_history"].append(entry)
    job["updated_at_utc"] = utc_now()

    if job["attempts"] >= job["max_retries"]:
        job["status"] = "escalated"
        return 2, {
            "status": "escalated",
            "job": job,
            "message": f"Retry cap ({job['max_retries']}) reached. Escalated for human review.",
        }

    job["status"] = "rework"
    return 0, {"status": "ok", "job": job}


def cmd_pass(args: argparse.Namespace, state: dict) -> tuple[int, dict]:
    job = state["jobs"].get(args.job_id)
    if not job:
        return 1, {"status": "error", "error": f"Unknown job_id '{args.job_id}'."}

    job["status"] = "completed"
    job["output_mp4"] = args.output_mp4
    job["updated_at_utc"] = utc_now()
    return 0, {"status": "ok", "job": job}


def cmd_summary(args: argparse.Namespace, state: dict) -> tuple[int, dict]:
    counts = {
        "incomplete": 0,
        "in_progress": 0,
        "rework": 0,
        "completed": 0,
        "escalated": 0,
    }
    by_status = {k: [] for k in counts}
    for jid, job in state["jobs"].items():
        st = job.get("status", "incomplete")
        counts[st] = counts.get(st, 0) + 1
        by_status.setdefault(st, []).append(jid)

    return 0, {
        "status": "ok",
        "total_jobs": len(state["jobs"]),
        "counts": counts,
        "jobs_by_status": by_status,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic job state tracker for incomplete, rework, completed, and escalated exercise videos."
    )
    parser.add_argument("--state", required=True, help="Path to jobs_state.json.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="Queue a new exercise video job as incomplete.")
    p_add.add_argument("--job-id", required=True)
    p_add.add_argument("--exercise", required=True)
    p_add.add_argument("--sex", required=True, choices=["male", "female"])
    p_add.add_argument("--storyboard", default=None)
    p_add.add_argument("--max-retries", type=int, default=3)
    p_add.add_argument("--overwrite", action="store_true")

    sub.add_parser("claim", help="Claim the next rework or incomplete job and increment attempt count.")

    p_rw = sub.add_parser("rework", help="Mark a job for rework with reviewer feedback (auto-escalates at retry cap).")
    p_rw.add_argument("--job-id", required=True)
    p_rw.add_argument("--reason", required=True)
    p_rw.add_argument("--fix", default="")

    p_pass = sub.add_parser("pass", help="Mark a QA-verified job as completed.")
    p_pass.add_argument("--job-id", required=True)
    p_pass.add_argument("--output-mp4", required=True)

    sub.add_parser("summary", help="Print counts and job IDs grouped by status.")

    args = parser.parse_args()
    state = load_state(args.state)

    dispatch = {
        "add": cmd_add,
        "claim": cmd_claim,
        "rework": cmd_rework,
        "pass": cmd_pass,
        "summary": cmd_summary,
    }
    code, payload = dispatch[args.command](args, state)
    if args.command != "summary" and code in {0, 2}:
        save_state(args.state, state)

    print(json.dumps(payload, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
