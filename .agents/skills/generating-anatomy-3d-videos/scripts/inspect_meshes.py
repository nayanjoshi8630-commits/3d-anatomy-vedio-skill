#!/usr/bin/env python3
"""Extract exact mesh names, laterality, and geometry stats from .glb/.gltf or .blend files.

Pure-Python mode (no Blender required for .glb/.gltf):
  python3 scripts/inspect_meshes.py --input assets/male_musculature.glb \
    --sex male --output assets/mesh_inventory_male.json

Blender mode (for .blend files):
  blender -b assets/male_musculature.blend --python-exit-code 1 \
    -P scripts/inspect_meshes.py -- --input assets/male_musculature.blend \
    --sex male --output assets/mesh_inventory_male.json
"""

import argparse
import json
import os
import re
import struct
import sys
from datetime import datetime, timezone


def infer_laterality(name: str) -> str:
    low = name.strip().lower()
    if re.search(r"([._\-\s](l|left))$|^left[\s_\-]", low):
        return "left"
    if re.search(r"([._\-\s](r|right))$|^right[\s_\-]", low):
        return "right"
    return "midline_or_unspecified"


def strip_laterality_suffix(name: str) -> str:
    cleaned = re.sub(r"([._\-\s](l|r|left|right))$", "", name.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"^(left|right)[\s_\-]+", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def inspect_glb_or_gltf(path: str) -> list[dict]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".glb":
        with open(path, "rb") as f:
            header = f.read(12)
            if len(header) < 12:
                raise ValueError("Invalid GLB file: truncated header.")
            magic, version, _length = struct.unpack("<4sII", header)
            if magic != b"glTF":
                raise ValueError(f"Invalid GLB magic bytes: {magic!r}")
            chunk_len, chunk_type = struct.unpack("<II", f.read(8))
            if chunk_type != 0x4E4F534A:  # JSON
                raise ValueError("First GLB chunk is not JSON.")
            gltf = json.loads(f.read(chunk_len).decode("utf-8"))
    elif ext == ".gltf":
        with open(path, "r", encoding="utf-8") as f:
            gltf = json.load(f)
    else:
        raise ValueError(f"Unsupported extension for pure-Python parser: {ext}")

    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])
    accessors = gltf.get("accessors", [])

    # Build parent lookup for hierarchy paths
    parent_map = {}
    for idx, node in enumerate(nodes):
        for child_idx in node.get("children", []):
            parent_map[child_idx] = idx

    def node_path(idx: int) -> str:
        parts = []
        cur = idx
        visited = set()
        while cur is not None and cur not in visited:
            visited.add(cur)
            parts.append(nodes[cur].get("name") or f"node_{cur}")
            cur = parent_map.get(cur)
        return "/".join(reversed(parts))

    records = []
    for idx, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        mesh_idx = node["mesh"]
        mesh = meshes[mesh_idx]
        node_name = node.get("name") or mesh.get("name") or f"mesh_{mesh_idx}"

        vert_count = 0
        tri_count = 0
        for prim in mesh.get("primitives", []):
            pos_acc = prim.get("attributes", {}).get("POSITION")
            if pos_acc is not None and pos_acc < len(accessors):
                vert_count += int(accessors[pos_acc].get("count", 0))
            idx_acc = prim.get("indices")
            if idx_acc is not None and idx_acc < len(accessors):
                tri_count += int(accessors[idx_acc].get("count", 0)) // 3

        records.append(
            {
                "mesh_name": node_name,
                "base_name": strip_laterality_suffix(node_name),
                "laterality": infer_laterality(node_name),
                "hierarchy": node_path(idx),
                "vertices": vert_count,
                "triangles": tri_count,
            }
        )

    records.sort(key=lambda r: r["mesh_name"].lower())
    return records


def inspect_blend() -> list[dict]:
    import bpy

    bpy.context.view_layer.update()
    records = []
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        cols = [c.name for c in obj.users_collection]
        verts = len(obj.data.vertices)
        tris = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
        records.append(
            {
                "mesh_name": obj.name,
                "base_name": strip_laterality_suffix(obj.name),
                "laterality": infer_laterality(obj.name),
                "hierarchy": "/".join(cols) if cols else "Scene Collection",
                "vertices": verts,
                "triangles": tris,
            }
        )
    records.sort(key=lambda r: r["mesh_name"].lower())
    return records


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(
        description="Dump exact 3D mesh names and stats from a .glb, .gltf, or .blend anatomy file."
    )
    parser.add_argument("--input", required=True, help="Path to .glb, .gltf, or .blend anatomy file.")
    parser.add_argument("--sex", required=True, choices=["male", "female"], help="Sex of the inspected atlas.")
    parser.add_argument("--output", required=True, help="Output JSON inventory path.")
    args = parser.parse_args(argv)

    in_path = os.path.abspath(args.input)
    if not os.path.exists(in_path):
        print(json.dumps({"status": "error", "error": f"Input file not found: {in_path}"}), file=sys.stderr)
        return 1

    ext = os.path.splitext(in_path)[1].lower()
    if ext == ".blend":
        try:
            import bpy  # noqa: F401
        except ImportError:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "error": "Inspecting .blend requires running inside Blender: blender -b <file.blend> --python-exit-code 1 -P scripts/inspect_meshes.py -- ...",
                    }
                ),
                file=sys.stderr,
            )
            return 1
        records = inspect_blend()
    else:
        records = inspect_glb_or_gltf(in_path)

    laterality_counts = {"left": 0, "right": 0, "midline_or_unspecified": 0}
    total_tris = 0
    for r in records:
        laterality_counts[r["laterality"]] += 1
        total_tris += r["triangles"]

    inventory = {
        "schema_version": "1.0.0",
        "sex": args.sex,
        "source_file": os.path.basename(in_path),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total_meshes": len(records),
            "total_triangles": total_tris,
            "laterality_counts": laterality_counts,
        },
        "meshes": records,
    }

    out_path = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(inventory, f, indent=2)

    print(
        json.dumps(
            {
                "status": "ok",
                "output": out_path,
                "summary": inventory["summary"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
