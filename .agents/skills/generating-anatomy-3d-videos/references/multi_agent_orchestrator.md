# 4-Agent Exercise Video Orchestration Loop & State Tracker

Use this architecture when batch-producing anatomical exercise explainers so scripting, rendering, visual QA, and job state stay decoupled and auditable.

## The 4 Roles

### 1. Exercise Script Agent (Phase-Level Storyboard Author)
- **Input:** Claimed job from `scripts/job_tracker.py claim` (plus any `rework_history` feedback on retries).
- **Output:** A phase-based `storyboard.json` conforming to `assets/storyboard_schema.json` (phases: `setup` -> `eccentric` -> `isometric` -> `concentric`).
- **Rule:** Never write literal frame-by-frame prose. Specify movement phases, start/end frames, TA2 primary/synergist muscles, camera presets, layer-peel flags, and `motion_source` (`mocap_library`, `text_to_motion`, `video_mocap`, or `static_turntable`).
- **Gate:** Run `python3 scripts/validate_storyboard.py --storyboard <path> --verify-muscles` before handing off.

### 2. Creator / Render Agent (Deterministic Pipeline Executor)
- **Input:** Validated `storyboard.json`.
- **Actions:**
  1. Resolve muscles via `scripts/resolve_anatomy.py`.
  2. Attach skeletal motion clip (`.bvh` / `.fbx` / `.glb`) if `motion_source.type != "static_turntable"` (see `references/motion_sources_guide.md`).
  3. Render via `scripts/render_scene.py` (test frame first, then sequence).
  4. Apply layer peeling & ray-cast anchor projection (`scripts/peel_and_project.py`) and composite non-crossing labels (`scripts/layout_labels.py`).
  5. Encode BT.709 H.264 MP4 via `scripts/encode_bt709.sh`.

### 3. Reviewer / QA Agent (Fail-Closed Technical + Visual Auditor)
- **Step A (Technical Gate):** Run:
  ```bash
  python3 scripts/qc_media.py --input output/<job_id>.mp4     --aspect 16:9 --extract-keyframes output/qc_<job_id>
  ```
  If exit code != `0`, reject immediately with the exact `failures` list.
- **Step B (Visual Audit):** Inspect `qc_start.png`, `qc_mid.png`, and `qc_late.png` to verify:
  - Target primary muscles are clearly highlighted in saturated crimson (not washed out).
  - Labels match the highlighted muscles with zero clipped text or crossed leader lines.
  - Camera angle shows the active muscle during the eccentric/concentric peak.
- **Decision:** Call `job_tracker.py pass` on approval, or `job_tracker.py rework --reason ... --fix ...` with concrete corrective instructions.

### 4. State Tracker (Deterministic Ledger — Never LLM Memory)
- Backed by `scripts/job_tracker.py` and `output/jobs_state.json`.
- Lifecycle: `incomplete` -> `in_progress` -> `rework` (capped at `max_retries = 3`) -> `completed` or `escalated`.
- Rework jobs always take priority on `claim`, and hitting the retry cap exits with code `2` (`escalated`) so a failing render never loops infinitely.
