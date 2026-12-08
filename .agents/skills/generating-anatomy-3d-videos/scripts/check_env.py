#!/usr/bin/env python3
"""Preflight environment checker for generating-anatomy-3d-videos."""

import argparse
import json
import platform
import shutil
import subprocess
import sys


def run_cmd(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def check_blender() -> dict:
    path = shutil.which("blender")
    if not path:
        return {"installed": False, "path": None, "version": None, "engines": []}
    code, out = run_cmd([path, "--version"])
    version = out.splitlines()[0] if code == 0 and out else "unknown"
    _, eng_out = run_cmd([path, "-b", "-E", "help"])
    engines = [
        line.strip()
        for line in eng_out.splitlines()
        if line.strip().startswith(("BLENDER_EEVEE", "CYCLES"))
    ]
    return {"installed": True, "path": path, "version": version, "engines": engines}


def check_gpu() -> dict:
    nvidia = {"available": False, "summary": None}
    if shutil.which("nvidia-smi"):
        code, out = run_cmd(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"]
        )
        if code == 0 and out:
            nvidia = {"available": True, "summary": out.splitlines()[0]}

    vulkan = {"available": False}
    if shutil.which("vulkaninfo"):
        code, _ = run_cmd(["vulkaninfo", "--summary"])
        vulkan["available"] = code == 0

    return {"nvidia": nvidia, "vulkan": vulkan}


def check_media_and_node() -> dict:
    return {
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "node": bool(shutil.which("node")),
        "npx": bool(shutil.which("npx")),
        "uvx": bool(shutil.which("uvx")),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify Blender, GPU, FFmpeg, and Node/Remotion readiness for 3D anatomy rendering."
    )
    parser.add_argument(
        "--require-blender",
        action="store_true",
        help="Exit non-zero if Blender or FFmpeg is missing.",
    )
    args = parser.parse_args()

    blender = check_blender()
    gpu = check_gpu()
    tools = check_media_and_node()

    # Determine recommended default backend
    os_name = platform.system().lower()
    if blender["installed"] and os_name == "linux" and (gpu["nvidia"]["available"] or gpu["vulkan"]["available"]):
        recommended_engine = "blender_eevee_next"
    elif blender["installed"]:
        recommended_engine = "blender_cycles_fallback"
    elif tools["node"] and tools["npx"]:
        recommended_engine = "remotion_r3f"
    else:
        recommended_engine = "none"

    report = {
        "os": platform.platform(),
        "python": platform.python_version(),
        "blender": blender,
        "gpu": gpu,
        "tools": tools,
        "recommended_engine": recommended_engine,
        "ready": bool(tools["ffmpeg"] and tools["ffprobe"] and recommended_engine != "none"),
    }

    print(json.dumps(report, indent=2))

    if args.require_blender and not (blender["installed"] and tools["ffmpeg"] and tools["ffprobe"]):
        return 1
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
