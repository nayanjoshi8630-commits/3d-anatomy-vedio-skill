#!/usr/bin/env python3
"""Hardware, Blender engine, and Remotion GPU preflight detector.

Run standalone before queuing any 3D render batch:
  python3 scripts/detect_gpu.py
  python3 scripts/detect_gpu.py --prefer remotion
"""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys


def run_cmd(cmd: list[str], timeout: int = 12) -> tuple[int, str]:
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


def parse_nvidia_driver_major(version_str: str | None) -> int | None:
    if not version_str:
        return None
    m = re.match(r"(\d+)", version_str.strip())
    return int(m.group(1)) if m else None


def probe_nvidia() -> dict:
    if not shutil.which("nvidia-smi"):
        return {"available": False, "gpus": [], "driver_version": None, "optix_ready": False}
    code, out = run_cmd(
        ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"]
    )
    if code != 0 or not out:
        return {"available": False, "gpus": [], "driver_version": None, "optix_ready": False}

    gpus = []
    driver_ver = None
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            gpus.append({"name": parts[0], "driver": parts[1], "vram": parts[2]})
            driver_ver = driver_ver or parts[1]

    major = parse_nvidia_driver_major(driver_ver)
    has_rtx = any("rtx" in g["name"].lower() or "l4" in g["name"].lower() or "a10" in g["name"].lower() for g in gpus)
    optix_ready = bool(gpus and major is not None and major >= 575 and has_rtx)
    return {
        "available": bool(gpus),
        "gpus": gpus,
        "driver_version": driver_ver,
        "driver_major": major,
        "optix_ready": optix_ready,
    }


def probe_vulkan() -> dict:
    if not shutil.which("vulkaninfo"):
        return {"available": False, "devices": [], "software_only": False}
    code, out = run_cmd(["vulkaninfo", "--summary"])
    if code != 0 or not out:
        return {"available": False, "devices": [], "software_only": False}
    devices = re.findall(r"deviceName\s*=\s*(.+)", out)
    devices = [d.strip() for d in devices]
    software_only = bool(devices) and all(
        any(sw in d.lower() for sw in ("llvmpipe", "lavapipe", "swiftshader")) for d in devices
    )
    return {"available": bool(devices), "devices": devices, "software_only": software_only}


def probe_blender() -> dict:
    path = shutil.which("blender")
    if not path:
        return {"installed": False, "version": None, "eevee_engine_id": None, "engines": []}
    code, ver_out = run_cmd([path, "--version"])
    version = ver_out.splitlines()[0] if code == 0 and ver_out else "unknown"
    _, eng_out = run_cmd([path, "-b", "-E", "help"])
    engines = [
        line.strip()
        for line in eng_out.splitlines()
        if line.strip() in {"BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "CYCLES", "BLENDER_WORKBENCH"}
    ]
    eevee_id = None
    if "BLENDER_EEVEE_NEXT" in engines:
        eevee_id = "BLENDER_EEVEE_NEXT"
    elif "BLENDER_EEVEE" in engines:
        eevee_id = "BLENDER_EEVEE"
    return {
        "installed": True,
        "path": path,
        "version": version,
        "eevee_engine_id": eevee_id,
        "engines": engines,
    }


def probe_docker_caps() -> dict:
    in_docker = os.path.exists("/.dockerenv")
    caps = os.environ.get("NVIDIA_DRIVER_CAPABILITIES", "")
    missing_graphics_cap = in_docker and bool(shutil.which("nvidia-smi")) and (
        "all" not in caps.lower() and "graphics" not in caps.lower()
    )
    return {
        "in_docker": in_docker,
        "nvidia_driver_capabilities": caps or None,
        "missing_graphics_cap": missing_graphics_cap,
    }


def probe_remotion() -> dict:
    node = shutil.which("node")
    npx = shutil.which("npx")
    return {"node": bool(node), "npx": bool(npx)}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Probe GPU, Vulkan, Blender EEVEE/Cycles engines, and Remotion readiness."
    )
    parser.add_argument(
        "--prefer",
        default="auto",
        choices=["auto", "blender", "remotion"],
        help="Preferred backend when multiple engines are installed.",
    )
    args = parser.parse_args()

    os_name = platform.system().lower()
    nvidia = probe_nvidia()
    vulkan = probe_vulkan()
    blender = probe_blender()
    docker = probe_docker_caps()
    remotion = probe_remotion()

    warnings = []
    if docker["missing_graphics_cap"]:
        warnings.append(
            "Running inside Docker without NVIDIA_DRIVER_CAPABILITIES=all (or graphics). "
            "EEVEE Next may fail with EGL_BAD_MATCH; relaunch container with -e NVIDIA_DRIVER_CAPABILITIES=all."
        )
    if vulkan["software_only"]:
        warnings.append("Vulkan only exposes software rasterizer (llvmpipe/lavapipe); EEVEE performance will be degraded.")
    if os_name == "windows":
        warnings.append("Headless EEVEE Next is unsupported on headless Windows; use Cycles or Remotion.")

    selected_backend = "none"
    blender_cli_flags = []
    cycles_device = "CPU"
    remotion_gl = "swangle"

    if nvidia["optix_ready"]:
        cycles_device = "OPTIX"
    elif nvidia["available"]:
        cycles_device = "CUDA"
    elif os_name == "darwin":
        cycles_device = "METAL"

    if nvidia["available"] or (vulkan["available"] and not vulkan["software_only"]):
        remotion_gl = "angle-egl" if os_name == "linux" else "angle"

    has_hw_gpu_linux = os_name == "linux" and (
        (nvidia["available"] and not docker["missing_graphics_cap"])
        or (vulkan["available"] and not vulkan["software_only"])
    )

    if args.prefer == "remotion" and remotion["npx"]:
        selected_backend = "remotion_r3f"
    elif blender["installed"] and has_hw_gpu_linux and blender["eevee_engine_id"]:
        selected_backend = "blender_eevee_next"
        if vulkan["available"] and not vulkan["software_only"]:
            blender_cli_flags = ["--gpu-backend", "vulkan"]
    elif blender["installed"]:
        selected_backend = "blender_cycles"
    elif remotion["npx"]:
        selected_backend = "remotion_r3f"

    report = {
        "os": platform.platform(),
        "selected_backend": selected_backend,
        "recommended_blender_engine": blender["eevee_engine_id"] if selected_backend == "blender_eevee_next" else "CYCLES",
        "recommended_blender_flags": blender_cli_flags,
        "recommended_cycles_device": cycles_device,
        "recommended_remotion_gl": remotion_gl,
        "blender": blender,
        "nvidia": nvidia,
        "vulkan": vulkan,
        "docker": docker,
        "remotion": remotion,
        "warnings": warnings,
    }
    print(json.dumps(report, indent=2))
    return 0 if selected_backend != "none" else 1


if __name__ == "__main__":
    sys.exit(main())
