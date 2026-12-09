#!/usr/bin/env python3
"""Non-crossing two-sided boundary label solver & 2x supersampled Pillow compositor.

Examples:
  # Layout-only dry run (outputs layout JSON + zero-crossing verification):
  python3 scripts/layout_labels.py --anchors output/anchors.json --layout-out output/label_layout.json

  # Full frame compositing onto rendered PNG sequence:
  python3 scripts/layout_labels.py --anchors output/anchors.json \
    --frames-dir output/frames --output-dir output/labeled_frames
"""

import argparse
import json
import os
import sys


def ccw(ax, ay, bx, by, cx, cy) -> float:
    return (cy - ay) * (bx - ax) - (by - ay) * (cx - ax)


def segments_intersect(p1, p2, p3, p4) -> bool:
    """Return True if open line segments p1-p2 and p3-p4 strictly cross."""
    d1 = ccw(p3[0], p3[1], p4[0], p4[1], p1[0], p1[1])
    d2 = ccw(p3[0], p3[1], p4[0], p4[1], p2[0], p2[1])
    d3 = ccw(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
    d4 = ccw(p1[0], p1[1], p2[0], p2[1], p4[0], p4[1])
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    )


def solve_column_slots(anchors: list[dict], res_y: int, top_pad: float, bottom_pad: float, min_gap: float) -> list[dict]:
    """Assign vertically ordered non-overlapping label Y positions in O(n log n) time.

    Slots are ordered by anchor Y; crossings that remain because anchors differ in X are
    removed afterwards by untangle_side() (swap-based, terminates at zero crossings).
    """
    if not anchors:
        return []

    ordered = sorted(anchors, key=lambda a: (a["y"], a["x"]))
    n = len(ordered)
    usable_h = max(res_y - top_pad - bottom_pad, min_gap * n)
    effective_gap = min(min_gap, usable_h / max(n, 1))

    # Forward pass: push overlapping labels downward
    ys = []
    for i, a in enumerate(ordered):
        y = max(top_pad, min(res_y - bottom_pad, a["y"]))
        if i > 0 and y < ys[i - 1] + effective_gap:
            y = ys[i - 1] + effective_gap
        ys.append(y)

    # Backward pass: pull back inside bottom margin without creating overlaps
    overflow = ys[-1] - (res_y - bottom_pad)
    if overflow > 0:
        ys[-1] -= overflow
        for i in range(n - 2, -1, -1):
            if ys[i] > ys[i + 1] - effective_gap:
                ys[i] = ys[i + 1] - effective_gap

    results = []
    for a, ly in zip(ordered, ys):
        results.append({**a, "label_y": round(ly, 2)})
    return results


def enforce_gap(items: list[dict], res_y: int, top_pad: float, bottom_pad: float, min_gap: float) -> None:
    """Re-separate label slots after temporal damping so pills never overlap or leave the frame."""
    if not items:
        return
    order = sorted(items, key=lambda it: it["label_pos"][1])
    n = len(order)
    gap = min(min_gap, max(res_y - top_pad - bottom_pad, 1.0) / max(n, 1))
    ys = []
    for i, it in enumerate(order):
        y = max(top_pad, min(res_y - bottom_pad, it["label_pos"][1]))
        if i > 0 and y < ys[i - 1] + gap:
            y = ys[i - 1] + gap
        ys.append(y)
    overflow = ys[-1] - (res_y - bottom_pad)
    if overflow > 0:
        ys[-1] -= overflow
        for i in range(n - 2, -1, -1):
            if ys[i] > ys[i + 1] - gap:
                ys[i] = ys[i + 1] - gap
    for it, y in zip(order, ys):
        y = round(y, 2)
        it["elbow"][1] = it["label_pos"][1] = y


def untangle_side(items: list[dict], max_passes: int = 200) -> None:
    """Swap label slots of crossing leaders until none cross.

    All elbows of one side share an X, so swapping the slot Ys of two crossing
    anchor->elbow segments strictly shortens their total length; this terminates.
    """
    for _ in range(max_passes):
        changed = False
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                if segments_intersect(a["anchor"], a["elbow"], b["anchor"], b["elbow"]):
                    ya, yb = a["elbow"][1], b["elbow"][1]
                    a["elbow"][1] = a["label_pos"][1] = yb
                    b["elbow"][1] = b["label_pos"][1] = ya
                    changed = True
        if not changed:
            return


def compute_frame_layout(
    anchors: list[dict],
    res_x: int,
    res_y: int,
    prev_positions: dict[str, float],
    damping: float = 0.35,
) -> tuple[list[dict], int]:
    """Partition visible anchors into left/right margins and route non-crossing po-leaders."""
    visible = [a for a in anchors if a.get("visible", True)]
    mid_x = res_x * 0.5
    margin_x_left = round(res_x * 0.16, 2)
    margin_x_right = round(res_x * 0.84, 2)
    elbow_offset = round(res_x * 0.035, 2)
    top_pad = res_y * 0.08
    bottom_pad = res_y * 0.08
    min_gap = max(36.0, res_y * 0.042)

    left_group = [a for a in visible if a["x"] < mid_x]
    right_group = [a for a in visible if a["x"] >= mid_x]

    left_solved = solve_column_slots(left_group, res_y, top_pad, bottom_pad, min_gap)
    right_solved = solve_column_slots(right_group, res_y, top_pad, bottom_pad, min_gap)

    placed = []
    for side, group, label_x in (("left", left_solved, margin_x_left), ("right", right_solved, margin_x_right)):
        for item in group:
            key = item["mesh_name"]
            ly = item["label_y"]
            # Apply gentle temporal damping across frames
            if key in prev_positions:
                ly = round(prev_positions[key] * (1.0 - damping) + ly * damping, 2)
            prev_positions[key] = ly

            elbow_x = (label_x + elbow_offset) if side == "left" else (label_x - elbow_offset)
            # Two-segment po-leader: (anchor) -> (elbow_x, label_y) -> (label_x, label_y)
            placed.append(
                {
                    "mesh_name": key,
                    "label": item["label"],
                    "ta2_id": item.get("ta2_id"),
                    "side": side,
                    "anchor": [item["x"], item["y"]],
                    "elbow": [elbow_x, ly],
                    "label_pos": [label_x, ly],
                }
            )

    for side in ("left", "right"):
        side_items = [p for p in placed if p["side"] == side]
        enforce_gap(side_items, res_y, top_pad, bottom_pad, min_gap)
        untangle_side(side_items)
    for p in placed:  # keep temporal damping state consistent with the final slots
        prev_positions[p["mesh_name"]] = p["label_pos"][1]

    # Verify zero leader-line crossings across all placed labels
    crossings = 0
    for i in range(len(placed)):
        a1, e1 = placed[i]["anchor"], placed[i]["elbow"]
        for j in range(i + 1, len(placed)):
            if placed[i]["side"] != placed[j]["side"]:
                continue
            a2, e2 = placed[j]["anchor"], placed[j]["elbow"]
            if segments_intersect(a1, e1, a2, e2):
                crossings += 1

    return placed, crossings


def composite_frame_pillow(frame_path: str, out_path: str, placed: list[dict], font_path: str | None, supersample: int = 2):
    """Render 2x supersampled high-contrast callouts (white text + dark pill halo) onto PNG frame."""
    from PIL import Image, ImageDraw, ImageFont

    base = Image.open(frame_path).convert("RGBA")
    w, h = base.size
    ss = max(1, supersample)

    overlay = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def load_font(size: int):
        try:
            if font_path and os.path.exists(font_path):
                return ImageFont.truetype(font_path, size)
            return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
        except Exception:
            return ImageFont.load_default()

    font_size = max(18, int(h * 0.022)) * ss
    font = load_font(font_size)
    # Shrink (never below 12 px) until every pill fits between the frame edge and its label column
    edge = 8 * ss
    min_size = 12 * ss
    while font_size > min_size:
        fits = True
        for item in placed:
            bb = draw.textbbox((0, 0), item["label"], font=font)
            need = (bb[2] - bb[0]) + 24 * ss
            lx = item["label_pos"][0] * ss
            room = (lx - edge) if item["side"] == "left" else (w * ss - edge - lx)
            if need > room:
                fits = False
                break
        if fits:
            break
        font_size -= ss
        font = load_font(font_size)

    line_w = max(2, int(h * 0.0022)) * ss
    dot_r = max(4, int(h * 0.0045)) * ss
    pad_x = 12 * ss
    pad_y = 6 * ss

    for item in placed:
        ax, ay = item["anchor"][0] * ss, item["anchor"][1] * ss
        ex, ey = item["elbow"][0] * ss, item["elbow"][1] * ss
        lx, ly = item["label_pos"][0] * ss, item["label_pos"][1] * ss

        # High-contrast luminance leader line (dark halo + crisp white inner stroke for yuv420p clarity)
        draw.line([(ax, ay), (ex, ey), (lx, ly)], fill=(10, 11, 13, 220), width=line_w + 2 * ss)
        draw.line([(ax, ay), (ex, ey), (lx, ly)], fill=(245, 248, 255, 245), width=line_w)

        # Surface anchor dot
        draw.ellipse((ax - dot_r, ay - dot_r, ax + dot_r, ay + dot_r), fill=(255, 255, 255, 255), outline=(10, 11, 13, 255), width=max(1, ss))

        # Label pill box
        text = item["label"]
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

        if item["side"] == "left":
            bx1 = lx - tw - 2 * pad_x
            bx2 = lx
        else:
            bx1 = lx
            bx2 = lx + tw + 2 * pad_x
        by1 = ly - th * 0.5 - pad_y
        by2 = ly + th * 0.5 + pad_y

        draw.rounded_rectangle(
            (bx1, by1, bx2, by2),
            radius=6 * ss,
            fill=(10, 11, 13, 225),
            outline=(0, 229, 255, 210),
            width=max(1, ss),
        )
        draw.text((bx1 + pad_x, by1 + pad_y - bbox[1]), text, font=font, fill=(255, 255, 255, 255))

    if ss > 1:
        overlay = overlay.resize((w, h), Image.Resampling.LANCZOS)

    composited = Image.alpha_composite(base, overlay).convert("RGB")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    composited.save(out_path, format="PNG")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compute non-crossing boundary label layouts and composite 2x supersampled 2D callouts."
    )
    parser.add_argument("--anchors", required=True, help="Path to anchors.json from scripts/peel_and_project.py.")
    parser.add_argument("--frames-dir", default=None, help="Optional directory containing frame_0001.png ... to composite.")
    parser.add_argument("--output-dir", default=None, help="Output directory for labeled PNG frames.")
    parser.add_argument("--layout-out", default=None, help="Optional output JSON path for computed label coordinates.")
    parser.add_argument("--font", default=None, help="Optional .ttf font path for Pillow typography.")
    parser.add_argument("--supersample", type=int, default=2, help="Supersampling factor for anti-aliased leader lines (default: 2).")
    args = parser.parse_args()

    with open(args.anchors, "r", encoding="utf-8") as f:
        data = json.load(f)

    res_x, res_y = data["resolution"]
    frames = data["frames"]
    prev_positions: dict[str, float] = {}
    layouts = {}
    total_crossings = 0
    composited_count = 0

    for fkey in sorted(frames.keys(), key=lambda k: int(k)):
        placed, crossings = compute_frame_layout(frames[fkey], res_x, res_y, prev_positions)
        layouts[fkey] = placed
        total_crossings += crossings

        if args.frames_dir and args.output_dir:
            frame_num = int(fkey)
            in_png = os.path.join(args.frames_dir, f"frame_{frame_num:04d}.png")
            out_png = os.path.join(args.output_dir, f"frame_{frame_num:04d}.png")
            if os.path.exists(in_png):
                composite_frame_pillow(in_png, out_png, placed, args.font, args.supersample)
                composited_count += 1

    if args.layout_out:
        out_layout_path = os.path.abspath(args.layout_out)
        os.makedirs(os.path.dirname(out_layout_path), exist_ok=True)
        with open(out_layout_path, "w", encoding="utf-8") as f:
            json.dump({"resolution": [res_x, res_y], "total_crossings": total_crossings, "frames": layouts}, f, indent=2)

    result = {
        "status": "ok" if total_crossings == 0 else "warning",
        "frames_processed": len(layouts),
        "frames_composited": composited_count,
        "total_leader_crossings": total_crossings,
    }
    print(json.dumps(result, indent=2))
    return 0 if total_crossings == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
