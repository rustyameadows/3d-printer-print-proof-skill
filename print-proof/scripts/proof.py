#!/usr/bin/env python3
"""Compare one to three sliced FDM jobs at a shared physical scale."""

import argparse
from base64 import b64encode
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import numpy as np

from toolpaths import load

HERE = Path(__file__).resolve().parent
PALETTE = ["#c4dfe4", "#dcaa5d", "#5686be", "#ed8f6b", "#6b9982", "#a881aa",
           "#303842", "#d45f64", "#efe0ba", "#008f92", "#805948", "#adaeae"]
SHOTS = {"hero": "Full print", "plan": "From above", "detail": "Detail"}


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", nargs="+", type=Path, help="Sliced .gcode.3mf or text G-code")
    p.add_argument("-o", "--out", type=Path, required=True, help="New or empty output directory")
    p.add_argument("--title", default="Extrusion study")
    p.add_argument("--label", action="append", help="Repeat once per input, in order")
    p.add_argument("--plate", type=int, default=1, help="Plate number for sliced archives")
    p.add_argument("--filament-diameter", type=float, default=1.75, help="For flow-derived widths")
    p.add_argument("--fallback-width", type=float, default=.42)
    p.add_argument("--fallback-height", type=float, default=.2)
    p.add_argument("--colors", help="Comma-separated RRGGBB values in slot order")
    p.add_argument("--finishes", default="pla", help="pla, matte or silk. One value or one per slot")
    p.add_argument("--detail", nargs=3, type=float, metavar=("X", "Y", "WIDTH"),
                   help="Macro position relative to center, +Y up, and field width in mm")
    p.add_argument("--look", choices=["studio", "sunset"], default="studio")
    p.add_argument("--views", help="Comma-separated hero,plan,detail. Default hero plus requested detail")
    p.add_argument("--pixels", type=int, default=1400, help="Image width in pixels")
    p.add_argument("--samples", type=int, default=32, help="Cycles samples")
    p.add_argument("--blender", default="blender", help="Blender executable")
    p.add_argument("--blend", action="store_true", help="Keep editable Blender scenes")
    p.add_argument("--inspect-only", action="store_true", help="Skip Blender")
    p.add_argument("--render-from-z", type=float, help="Only mesh layers with top Z at or above this mm")
    args = p.parse_args(argv)
    if len(args.inputs) > 3 or (args.label and len(args.label) != len(args.inputs)):
        p.error("Use 1–3 files. Supply labels for all of them or none.")
    if args.plate < 1 or args.pixels < 64 or args.samples < 1:
        p.error("Use a positive plate number and sample count, and at least 64 pixels.")
    if args.inspect_only and args.blend:
        p.error("Saving .blend scenes requires rendering.")
    if args.detail and (not all(map(math.isfinite, args.detail)) or args.detail[2] <= 0):
        p.error("Use finite coordinates and a positive detail width.")
    if args.render_from_z is not None and not math.isfinite(args.render_from_z):
        p.error("Use a finite Z.")
    default = "hero,detail" if args.detail else "hero"
    args.views = list(dict.fromkeys((args.views or default).split(",")))
    if set(args.views) - SHOTS.keys() or ("detail" in args.views and not args.detail):
        p.error("Choose hero, plan or detail. Supply --detail X Y WIDTH for a detail view.")
    args.finishes = [s.strip().lower() for s in args.finishes.split(",")]
    if set(args.finishes) - {"pla", "matte", "silk"}:
        p.error("Finishes can be pla, matte or silk.")
    if args.colors:
        args.colors = ["#" + s.strip().lstrip("#") for s in args.colors.split(",")]
        if not all(re.fullmatch(r"#[\da-fA-F]{6}", c) for c in args.colors):
            p.error("Supply six hexadecimal digits per color.")
    args.out = args.out.resolve()
    return args


def prepare(path, label, args):
    s, info = load(path, args.plate, args.fallback_width, args.fallback_height,
                   args.filament_diameter)
    if np.any(np.diff(s[:, 0]) < 0):
        info["warnings"].append("Layer order decreases. Views are sorted by height.")
        s = s[np.argsort(s[:, 0], kind="stable")]
    z, offsets = np.unique(s[:, 0], return_index=True)
    if len(z) > 10000:
        raise ValueError("More than 10,000 heights. Use a smaller planar slice.")
    offsets = offsets.tolist() + [len(s)]
    # Include bead radii in the frame. Register by XY bounding center, without
    # scaling each object to fill the camera or relying on plate coordinates.
    r = s[:, 6:7] / 2
    lo = (np.minimum(s[:, 2:4], s[:, 4:6]) - r).min(0)
    hi = (np.maximum(s[:, 2:4], s[:, 4:6]) + r).max(0)
    center = (lo + hi) / 2
    s[:, 2:4] -= center
    s[:, 4:6] -= center
    n = int(s[:, 1].max()) + 1
    colors = (args.colors or info["colors"])[:n]
    if len(colors) < n:
        if args.colors:
            raise ValueError(f"Provide colors through slot {n}.")
        info["warnings"].append("Missing filament colors use an illustrative palette.")
        colors += [PALETTE[i % len(PALETTE)] for i in range(len(colors), n)]
    finishes = args.finishes * n if len(args.finishes) == 1 else args.finishes[:n]
    if len(finishes) != n:
        raise ValueError(f"Provide one finish or finishes through slot {n}.")
    slots = np.unique(s[:, 1]).astype(int)
    for color in dict.fromkeys(colors):
        same = [str(i+1) for i in slots if colors[i].lower() == color.lower()]
        if len(same) > 1:
            info["warnings"].append(f"Slots {', '.join(same)} share the color {color}.")
    if args.render_from_z is not None and not args.inspect_only:
        info["warnings"].append(f"Blender shows the section from Z {args.render_from_z:g} mm up.")
    part = dict(label=label, colors=colors, z=z.tolist(), offsets=offsets,
                warnings=info["warnings"], images=[], settings=info["settings"])
    lengths = np.linalg.norm(s[:, 2:4] - s[:, 4:6], axis=1)
    layers = []
    for height, start, end in zip(z, offsets, offsets[1:]):
        by_tool = np.bincount(s[start:end, 1].astype(int), weights=lengths[start:end])
        layers.append(dict(top_mm=height, path_mm_by_slot={str(i+1): round(v, 3)
                                                         for i, v in enumerate(by_tool) if v}))
    report = dict(label=label, slicer=info["slicer"], settings=info["settings"],
                  source_colors=info["colors"], colors=colors, finishes=finishes,
                  center_mm=center.tolist(), size_xy_mm=(hi-lo).tolist(), segments=len(s),
                  warnings=info["warnings"], layers=layers)
    return s, part, report


def render(s, part, report, shared, args, num, tmp):
    if args.render_from_z is not None:
        s = s[s[:, 0] >= args.render_from_z]
    if not len(s):
        raise ValueError("No paths in the requested Z section.")
    # Keep a shadow margin beyond the camera when meshing a macro alone.
    if args.views == ["detail"]:
        x, y, span = args.detail
        low = np.minimum(s[:, 2:4], s[:, 4:6]) - s[:, 6:7] / 2
        high = np.maximum(s[:, 2:4], s[:, 4:6]) + s[:, 6:7] / 2
        pad = np.array([span * .8, span * .8 + shared["bounds"][2]])
        s = s[np.all((high >= [x, y] - pad) & (low <= [x, y] + pad), axis=1)]
        if not len(s):
            raise ValueError("Detail lies outside the print.")
    if len(s) > 600_000:
        raise ValueError("Large mesh. Use --views detail with --detail X Y WIDTH, "
                         "--render-from-z, or --inspect-only.")
    shots = {k: str(args.out / f"{num:02}-{k}.png") for k in args.views}
    cfg = dict(shared, label=part["label"], shots=shots, colors=part["colors"], finishes=report["finishes"],
               samples=args.samples, pixels=args.pixels, detail=args.detail, look=args.look,
               blend=str(args.out / f"{num:02}.blend") if args.blend else None)
    np.save(tmp / "rows.npy", s)
    (tmp / "job.json").write_text(json.dumps(cfg), encoding="utf-8")
    subprocess.run([args.blender, "--background", "--factory-startup", "--disable-autoexec",
                    "--python-exit-code", "1", "-P", str(HERE / "render.py"), "--",
                    str(tmp / "rows.npy"), str(tmp / "job.json")], check=True)
    for view, file in shots.items():
        data = b64encode(Path(file).read_bytes()).decode("ascii")
        part["images"].append(dict(label=SHOTS[view], src="data:image/png;base64," + data))


def write_inspector(path, data):
    template = (HERE / "inspector.html").read_text(encoding="utf-8")
    # JSON sits in a non-executable script tag. Escape every possible end tag.
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    path.write_text(template.replace("__DATA__", payload), encoding="utf-8")


def run(args):
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        raise ValueError("Choose a new or empty output directory to protect earlier proofs.")
    labels = args.label or [f.stem.removesuffix(".gcode") for f in args.inputs]
    jobs = [prepare(file, label, args) for file, label in zip(args.inputs, labels)]
    if not args.inspect_only and not shutil.which(args.blender):
        raise ValueError("Blender unavailable. Set --blender PATH or use --inspect-only.")
    xy = np.max([report["size_xy_mm"] for _, _, report in jobs], axis=0)
    span = float(max(xy) * 1.06)
    if args.detail and args.detail[2] > span:
        span = args.detail[2]
    top = max(p["z"][-1] for _, p, _ in jobs)
    bottom = min(float(np.min(s[:, 0] - s[:, 7])) for s, _, _ in jobs)
    if args.render_from_z is not None:
        starts = [s[s[:, 0] >= args.render_from_z] for s, _, _ in jobs]
        if any(not len(s) for s in starts):
            raise ValueError("No model layers at this Z in at least one file.")
        bottom = min(float(np.min(s[:, 0] - s[:, 7])) for s in starts)
    bounds = [*xy.tolist(), top - bottom]
    shared = dict(bounds=bounds, bottom=bottom, mid=(top+bottom)/2,
                  focus=top, scale=max(bounds))
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = dict(title=args.title, look=args.look, detail=args.detail,
                    render_from_z=args.render_from_z, parts=[j[2] for j in jobs])
    (args.out / "summary.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    data = dict(title=args.title, span=span, detail=args.detail, parts=[])
    with tempfile.TemporaryDirectory() as scratch:
        for num, (rows, part, report) in enumerate(jobs, 1):
            print(f"{num}. {part['label']} · {len(part['z'])} layers · {len(rows):,} segments",
                  json.dumps(report["settings"]), flush=True)
            for warning in part["warnings"]:
                print(warning, file=sys.stderr)
            if not args.inspect_only:
                render(rows, part, report, shared, args, num, Path(scratch))
            part["paths"] = b64encode(rows.astype("<f4").tobytes()).decode("ascii")
            data["parts"].append(part)
    write_inspector(args.out / "index.html", data)
    print(args.out / "index.html")


if __name__ == "__main__":
    try:
        run(parse_args(sys.argv[1:]))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Print Proof — {exc}")
