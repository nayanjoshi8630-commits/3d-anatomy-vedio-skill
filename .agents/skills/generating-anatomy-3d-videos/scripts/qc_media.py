#!/usr/bin/env python3
"""Fail-closed FFprobe & FFmpeg QA gate for 3D anatomy videos.

Validates:
  1. h264 + yuv420p universal playback compliance
  2. Explicit BT.709 color_space, color_primaries, color_transfer, and tv color_range
  3. Aspect ratio, video-stream duration window, and container-vs-video duration drift
  4. Black-frame ratio (default fail > 8%) and silence ratio on audio tracks (default fail > 12%)
  5. Optional keyframe PNG extraction for multimodal / human visual spot-checking

Example:
  python3 scripts/qc_media.py --input output/male_quads.mp4 --aspect 16:9 --extract-keyframes output/qc_frames
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys


def run_cmd(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def parse_aspect(aspect_str: str) -> float:
    parts = aspect_str.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid aspect ratio '{aspect_str}'; expected W:H (e.g. 16:9 or 9:16).")
    return float(parts[0]) / float(parts[1])


def probe_media(path: str) -> dict:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries",
        "stream=index,codec_type,codec_name,profile,pix_fmt,width,height,r_frame_rate,avg_frame_rate,duration,color_space,color_primaries,color_transfer,color_range:format=duration,size",
        "-of", "json",
        path,
    ]
    code, out, err = run_cmd(cmd)
    if code != 0:
        raise RuntimeError(f"ffprobe failed: {err.strip() or out.strip()}")
    return json.loads(out)


def detect_black_ratio(path: str, video_duration: float) -> tuple[float, list[dict]]:
    cmd = [
        "ffmpeg", "-hide_banner", "-i", path,
        "-vf", "blackdetect=d=0.1:pix_th=0.08",
        "-an", "-f", "null", "-",
    ]
    code, _out, err = run_cmd(cmd)
    if code != 0:
        raise RuntimeError(f"ffmpeg blackdetect failed: {err.strip()}")

    segments = []
    total_black = 0.0
    for m in re.finditer(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", err):
        start, end, dur = float(m.group(1)), float(m.group(2)), float(m.group(3))
        segments.append({"start": start, "end": end, "duration": dur})
        total_black += dur

    ratio = (total_black / video_duration) if video_duration > 0 else 1.0
    return round(ratio, 4), segments


def detect_silence_ratio(path: str, audio_duration: float) -> tuple[float, list[dict]]:
    cmd = [
        "ffmpeg", "-hide_banner", "-i", path,
        "-af", "silencedetect=noise=-45dB:d=0.4",
        "-vn", "-f", "null", "-",
    ]
    code, _out, err = run_cmd(cmd)
    if code != 0:
        raise RuntimeError(f"ffmpeg silencedetect failed: {err.strip()}")

    segments = []
    total_silence = 0.0
    for m in re.finditer(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", err):
        end, dur = float(m.group(1)), float(m.group(2))
        segments.append({"start": round(max(0.0, end - dur), 3), "end": end, "duration": dur})
        total_silence += dur

    ratio = (total_silence / audio_duration) if audio_duration > 0 else 0.0
    return round(ratio, 4), segments


def extract_spot_keyframes(path: str, duration: float, out_dir: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    timestamps = [
        ("start", max(0.0, min(0.1, duration * 0.05))),
        ("mid", max(0.0, duration * 0.50)),
        ("late", max(0.0, duration * 0.90)),
    ]
    extracted = []
    for tag, ts in timestamps:
        out_png = os.path.join(out_dir, f"qc_{tag}.png")
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{ts:.3f}", "-i", path,
            "-frames:v", "1", out_png,
        ]
        code, _out, _err = run_cmd(cmd)
        if code == 0 and os.path.exists(out_png):
            extracted.append(out_png)
    return extracted


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed FFprobe/FFmpeg QA gate verifying BT.709, yuv420p, duration, black frames, and silence."
    )
    parser.add_argument("--input", required=True, help="Path to encoded MP4 video.")
    parser.add_argument("--aspect", default=None, help="Optional required aspect ratio (e.g., 16:9 or 9:16).")
    parser.add_argument("--min-duration", type=float, default=0.5, help="Minimum video stream duration in seconds (default: 0.5).")
    parser.add_argument("--max-duration", type=float, default=600.0, help="Maximum video stream duration in seconds (default: 600.0).")
    parser.add_argument("--max-black-ratio", type=float, default=0.08, help="Max allowed black-frame fraction (default: 0.08 = 8%%).")
    parser.add_argument("--max-silence-ratio", type=float, default=0.12, help="Max allowed silence fraction when audio is present (default: 0.12 = 12%%).")
    parser.add_argument("--extract-keyframes", default=None, help="Optional directory to dump start/mid/late PNG spot-check frames.")
    args = parser.parse_args()

    in_path = os.path.abspath(args.input)
    if not os.path.exists(in_path):
        print(json.dumps({"status": "fail", "failures": [f"Input file not found: {in_path}"]}, indent=2), file=sys.stderr)
        return 1

    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        print(json.dumps({"status": "fail", "failures": ["ffprobe and ffmpeg must be installed in PATH."]}, indent=2), file=sys.stderr)
        return 1

    failures = []
    warnings = []

    try:
        info = probe_media(in_path)
    except Exception as exc:
        print(json.dumps({"status": "fail", "failures": [str(exc)]}, indent=2), file=sys.stderr)
        return 1

    streams = info.get("streams", [])
    fmt = info.get("format", {})
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not v_stream:
        print(json.dumps({"status": "fail", "failures": ["No video stream found in file."]}, indent=2), file=sys.stderr)
        return 1

    if v_stream.get("codec_name") != "h264":
        failures.append(f"Expected codec_name 'h264', got '{v_stream.get('codec_name')}'.")
    if v_stream.get("pix_fmt") != "yuv420p":
        failures.append(f"Expected pix_fmt 'yuv420p' for universal playback, got '{v_stream.get('pix_fmt')}'.")

    expected_color = {
        "color_space": "bt709",
        "color_primaries": "bt709",
        "color_transfer": "bt709",
        "color_range": "tv",
    }
    for key, expected_val in expected_color.items():
        actual_val = v_stream.get(key)
        if actual_val != expected_val:
            failures.append(f"Color tag mismatch: {key}='{actual_val}' (expected '{expected_val}').")

    width = int(v_stream.get("width", 0))
    height = int(v_stream.get("height", 0))
    if args.aspect and width > 0 and height > 0:
        expected_ar = parse_aspect(args.aspect)
        actual_ar = width / height
        if abs(actual_ar - expected_ar) > 0.02:
            failures.append(f"Aspect ratio mismatch: {width}x{height} ({actual_ar:.3f}) != {args.aspect} ({expected_ar:.3f}).")

    video_dur = float(v_stream.get("duration") or fmt.get("duration") or 0.0)
    container_dur = float(fmt.get("duration") or video_dur)
    if video_dur < args.min_duration:
        failures.append(f"Video stream duration {video_dur:.3f}s < min {args.min_duration}s.")
    if video_dur > args.max_duration:
        failures.append(f"Video stream duration {video_dur:.3f}s > max {args.max_duration}s.")
    if abs(container_dur - video_dur) > 0.5:
        warnings.append(
            f"Container duration ({container_dur:.3f}s) differs from video stream duration ({video_dur:.3f}s) by >500ms; "
            "use video stream duration for multi-clip concatenation."
        )

    black_ratio = None
    silence_ratio = None
    try:
        black_ratio, _ = detect_black_ratio(in_path, video_dur)
        if black_ratio > args.max_black_ratio:
            failures.append(f"Black frame ratio {black_ratio:.2%} exceeds limit {args.max_black_ratio:.2%}.")
    except Exception as exc:
        failures.append(f"Black-frame check error: {exc}")

    if a_stream:
        audio_dur = float(a_stream.get("duration") or video_dur)
        try:
            silence_ratio, _ = detect_silence_ratio(in_path, audio_dur)
            if silence_ratio > args.max_silence_ratio:
                failures.append(f"Audio silence ratio {silence_ratio:.2%} exceeds limit {args.max_silence_ratio:.2%}.")
        except Exception as exc:
            failures.append(f"Silence check error: {exc}")

    keyframes = []
    if args.extract_keyframes and video_dur > 0:
        keyframes = extract_spot_keyframes(in_path, video_dur, os.path.abspath(args.extract_keyframes))

    report = {
        "status": "pass" if not failures else "fail",
        "file": os.path.basename(in_path),
        "video": {
            "codec": v_stream.get("codec_name"),
            "profile": v_stream.get("profile"),
            "pix_fmt": v_stream.get("pix_fmt"),
            "resolution": [width, height],
            "video_duration_s": round(video_dur, 3),
            "container_duration_s": round(container_dur, 3),
            "color_space": v_stream.get("color_space"),
            "color_primaries": v_stream.get("color_primaries"),
            "color_transfer": v_stream.get("color_transfer"),
            "color_range": v_stream.get("color_range"),
        },
        "checks": {
            "black_frame_ratio": black_ratio,
            "audio_present": bool(a_stream),
            "silence_ratio": silence_ratio,
            "extracted_keyframes": keyframes,
        },
        "warnings": warnings,
        "failures": failures,
    }
    print(json.dumps(report, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
