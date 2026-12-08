#!/usr/bin/env python3
"""Deterministic TA2 / FMA / UBERON anatomical query & laterality resolver.

Examples:
  python3 scripts/resolve_anatomy.py --query "left rectus femoris" --sex male
  python3 scripts/resolve_anatomy.py --query "rotator cuff" --sex female --inventory assets/mesh_inventory_female.json
"""

import argparse
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CROSSWALK = os.path.normpath(
    os.path.join(SCRIPT_DIR, "..", "assets", "ta2_fma_uberon_crosswalk.json")
)


def normalize_text(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s._\-]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def extract_laterality(token: str, default_lat: str) -> tuple[str, str]:
    """Extract left/right/bilateral qualifiers from a query clause."""
    cleaned = token
    lat = None

    if re.search(r"\b(bilateral|both|left and right)\b", cleaned):
        lat = "bilateral"
        cleaned = re.sub(r"\b(bilateral|both|left and right)\b", " ", cleaned)
    elif re.search(r"\b(left|sinister|sinistra)\b|([._\-\s]l)$", cleaned):
        lat = "left"
        cleaned = re.sub(r"\b(left|sinister|sinistra)\b", " ", cleaned)
        cleaned = re.sub(r"([._\-\s]l)$", "", cleaned)
    elif re.search(r"\b(right|dexter|dextra)\b|([._\-\s]r)$", cleaned):
        lat = "right"
        cleaned = re.sub(r"\b(right|dexter|dextra)\b", " ", cleaned)
        cleaned = re.sub(r"([._\-\s]r)$", "", cleaned)

    # Strip harmless filler words (sex/anatomy nouns)
    cleaned = re.sub(r"\b(male|female|human|muscle|muscles|the|of|my|show|highlight)\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if lat is None:
        lat = "bilateral" if default_lat == "auto" else default_lat
    return cleaned, lat


def build_lookup_indices(crosswalk: dict) -> tuple[dict, dict, dict]:
    muscles_by_id = {m["id"]: m for m in crosswalk["muscles"]}
    term_to_muscle = {}
    term_to_group = {}

    for m in crosswalk["muscles"]:
        candidates = [
            m["id"].replace("_", " "),
            m["english_name"],
            m["latin_name"],
            m["latin_name"].replace("Musculus ", "").replace("Musculi ", ""),
            m["ta2_id"],
            m["fma_id"],
            m["uberon_id"],
        ] + m.get("synonyms", []) + m.get("mesh_aliases", [])
        for c in candidates:
            key = normalize_text(c)
            if key:
                term_to_muscle[key] = m["id"]
                stripped = re.sub(r"\bmuscle(s)?\b", "", key).strip()
                if stripped:
                    term_to_muscle.setdefault(stripped, m["id"])

    for gid, g in crosswalk["groups"].items():
        candidates = [gid.replace("_", " "), g["label"], g["ta2_id"]] + g.get("synonyms", [])
        for c in candidates:
            key = normalize_text(c)
            if key:
                term_to_group[key] = gid
                stripped = re.sub(r"\bmuscle(s)?\b", "", key).strip()
                if stripped:
                    term_to_group.setdefault(stripped, gid)

    return muscles_by_id, term_to_muscle, term_to_group


def match_inventory_meshes(muscle: dict, laterality: str, inventory_meshes: list[dict]) -> list[str]:
    """Match a resolved muscle + laterality against actual meshes in a Chunk 2 inventory."""
    aliases = [normalize_text(a) for a in muscle.get("mesh_aliases", [])]
    aliases.append(normalize_text(muscle["english_name"]))
    aliases.append(normalize_text(muscle["latin_name"].replace("Musculus ", "")))
    aliases = list(dict.fromkeys([a for a in aliases if a]))

    want_lats = (
        {"midline_or_unspecified"}
        if muscle["laterality_mode"] == "midline"
        else ({"left", "right"} if laterality == "bilateral" else {laterality})
    )

    matched = []
    for item in inventory_meshes:
        base_norm = normalize_text(item.get("base_name", item["mesh_name"]))
        base_no_muscle = re.sub(r"\bmuscle(s)?\b", "", base_norm).strip()
        item_lat = item.get("laterality", "midline_or_unspecified")

        name_hit = any(
            alias == base_norm
            or alias == base_no_muscle
            or alias in base_norm
            for alias in aliases
        )
        if not name_hit:
            continue

        if muscle["laterality_mode"] == "midline":
            matched.append(item["mesh_name"])
        elif item_lat in want_lats or (laterality == "bilateral" and item_lat == "midline_or_unspecified"):
            matched.append(item["mesh_name"])

    return sorted(set(matched))


def expected_mesh_names(muscle: dict, laterality: str) -> list[str]:
    """Return canonical Z-Anatomy / TA2 expected mesh names when no inventory file is supplied."""
    base = muscle["mesh_aliases"][0]
    if muscle["laterality_mode"] == "midline":
        return [base]
    if laterality == "left":
        return [f"{base}.l"]
    if laterality == "right":
        return [f"{base}.r"]
    return [f"{base}.l", f"{base}.r"]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resolve natural-language muscle prompts into TA2/FMA/UBERON IDs and exact 3D mesh names."
    )
    parser.add_argument(
        "--query",
        required=True,
        help='Anatomical query or comma/and-separated list (e.g. "left rectus femoris, rotator cuff").',
    )
    parser.add_argument(
        "--sex",
        required=True,
        choices=["male", "female"],
        help="Target biological sex for atlas lookup and license isolation.",
    )
    parser.add_argument(
        "--laterality",
        default="auto",
        choices=["auto", "left", "right", "bilateral"],
        help="Default laterality when not specified in the query (default: auto -> bilateral).",
    )
    parser.add_argument(
        "--crosswalk",
        default=DEFAULT_CROSSWALK,
        help="Path to ta2_fma_uberon_crosswalk.json.",
    )
    parser.add_argument(
        "--inventory",
        default=None,
        help="Optional Chunk 2 mesh_inventory_<sex>.json path for strict fail-closed mesh verification.",
    )
    args = parser.parse_args()

    if not os.path.exists(args.crosswalk):
        print(
            json.dumps({"status": "error", "code": "CROSSWALK_NOT_FOUND", "path": args.crosswalk}, indent=2),
            file=sys.stderr,
        )
        return 1

    with open(args.crosswalk, "r", encoding="utf-8") as f:
        crosswalk = json.load(f)

    inventory_meshes = None
    inventory_sex = None
    if args.inventory:
        if not os.path.exists(args.inventory):
            print(
                json.dumps({"status": "error", "code": "INVENTORY_NOT_FOUND", "path": args.inventory}, indent=2),
                file=sys.stderr,
            )
            return 1
        with open(args.inventory, "r", encoding="utf-8") as f:
            inv_data = json.load(f)
        inventory_sex = inv_data.get("sex")
        if inventory_sex and inventory_sex != args.sex:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "code": "SEX_MISMATCH",
                        "error": f"Requested sex '{args.sex}' does not match inventory sex '{inventory_sex}'.",
                    },
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 1
        inventory_meshes = inv_data.get("meshes", [])

    muscles_by_id, term_to_muscle, term_to_group = build_lookup_indices(crosswalk)

    # Split on separators BEFORE normalizing: normalize_text() turns "," ";" "+" into spaces.
    raw_query = args.query.lower().strip()
    safe_query = re.sub(r"\bleft and right\b", "bilateral", raw_query)
    clauses = [
        normalize_text(c)
        for c in re.split(r"[,;+]|\band\b", safe_query)
        if normalize_text(c)
    ]

    resolved_items = []
    seen_keys = set()
    unresolved_clauses = []
    missing_from_inventory = []

    for clause in clauses:
        term, lat = extract_laterality(clause, args.laterality)
        if not term:
            continue

        matched_ids = []
        matched_group = None

        if term in term_to_muscle:
            matched_ids = [term_to_muscle[term]]
        elif term in term_to_group:
            gid = term_to_group[term]
            matched_group = crosswalk["groups"][gid]["label"]
            matched_ids = crosswalk["groups"][gid]["members"]
        else:
            unresolved_clauses.append(clause)
            continue

        for mid in matched_ids:
            m = muscles_by_id[mid]
            effective_lat = "midline" if m["laterality_mode"] == "midline" else lat
            dedup_key = (mid, effective_lat)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            if inventory_meshes is not None:
                mesh_names = match_inventory_meshes(m, effective_lat, inventory_meshes)
                if not mesh_names:
                    missing_from_inventory.append(
                        {
                            "id": mid,
                            "english_name": m["english_name"],
                            "ta2_id": m["ta2_id"],
                            "requested_laterality": effective_lat,
                        }
                    )
            else:
                mesh_names = expected_mesh_names(m, effective_lat)

            resolved_items.append(
                {
                    "id": m["id"],
                    "ta2_id": m["ta2_id"],
                    "latin_name": m["latin_name"],
                    "english_name": m["english_name"],
                    "fma_id": m["fma_id"],
                    "uberon_id": m["uberon_id"],
                    "region": m["region"],
                    "layer": m["layer"],
                    "laterality": effective_lat,
                    "expanded_from_group": matched_group,
                    "meshes": mesh_names,
                }
            )

    if unresolved_clauses:
        print(
            json.dumps(
                {
                    "status": "error",
                    "code": "UNKNOWN_TERM",
                    "sex": args.sex,
                    "unresolved_clauses": unresolved_clauses,
                    "hint": "Use standard English, Latin, or TA2/FMA/UBERON terms from assets/ta2_fma_uberon_crosswalk.json.",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    if missing_from_inventory:
        print(
            json.dumps(
                {
                    "status": "error",
                    "code": "MISSING_STRUCTURE",
                    "sex": args.sex,
                    "inventory": os.path.basename(args.inventory),
                    "missing_structures": missing_from_inventory,
                    "error": "One or more resolved muscles do not exist in the selected sex atlas. Do not approximate with a nearby mesh.",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    all_meshes = sorted({mesh for item in resolved_items for mesh in item["meshes"]})
    layers_present = sorted({item["layer"] for item in resolved_items})

    output = {
        "status": "ok",
        "sex": args.sex,
        "query": args.query,
        "inventory_verified": inventory_meshes is not None,
        "structure_count": len(resolved_items),
        "mesh_count": len(all_meshes),
        "layers_present": layers_present,
        "needs_layer_peeling": "deep" in layers_present or "intermediate" in layers_present,
        "target_meshes": all_meshes,
        "structures": resolved_items,
    }
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
