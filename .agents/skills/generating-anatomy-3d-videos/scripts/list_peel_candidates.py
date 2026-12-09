#!/usr/bin/env python3
"""List superficial meshes (fascia, tracts, retinacula, aponeuroses) to pass to peel_and_project.py --peel-meshes.

Example:
  python3 scripts/list_peel_candidates.py --inventory assets/mesh_inventory_male.json
  python3 scripts/list_peel_candidates.py --inventory assets/mesh_inventory_male.json --keywords fascia,iliotibial --format lines
"""

import argparse
import json
import sys

DEFAULT_KEYWORDS = ("fascia", "iliotibial", "retinaculum", "aponeurosis")


def main() -> int:
    p = argparse.ArgumentParser(description="Print superficial mesh names for layer peeling from a mesh inventory.")
    p.add_argument("--inventory", required=True, help="mesh_inventory_<sex>.json from inspect_meshes.py.")
    p.add_argument("--keywords", default=",".join(DEFAULT_KEYWORDS), help="Comma-separated name substrings to match.")
    p.add_argument("--format", choices=["csv", "lines", "json"], default="csv", help="Output format (default: csv for --peel-meshes).")
    args = p.parse_args()
    try:
        with open(args.inventory, "r", encoding="utf-8") as f:
            meshes = json.load(f)["meshes"]
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "error", "error": f"Cannot read inventory: {exc}"}), file=sys.stderr)
        return 2
    kws = [k.strip().lower() for k in args.keywords.split(",") if k.strip()]
    names = sorted(m["mesh_name"] for m in meshes if any(k in m["mesh_name"].lower() for k in kws))
    if not names:
        print(json.dumps({"status": "error", "error": "No meshes matched the keywords (atlas may have no superficial layers)."}), file=sys.stderr)
        return 2
    print(json.dumps(names, indent=2) if args.format == "json" else ("\n".join(names) if args.format == "lines" else ",".join(names)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
