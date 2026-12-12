#!/usr/bin/env python3
"""Render FDM prints from 3D models or existing toolpaths with Blender Cycles."""

import argparse
from array import array
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import numpy as np

import camera
import reel
from scout import scout
from slicing import add_arguments, resolve_input
from toolpaths import load

HERE = Path(__file__).resolve().parent
PALETTE = ["#e6ddce", "#dcaa5d", "#5686be", "#ed8f6b", "#6b9982", "#a881aa",
           "#303842", "#d45f64", "#efe0ba", "#008f92", "#805948", "#adaeae"]


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", nargs="+", type=Path, help="STL, OBJ, 3MF, or text G-code")
    p.add_argument("-o", "--out", type=Path, required=True, help="New or empty output folder")
    p.add_argument("--plate", type=int, default=1, help="One-based 3MF plate number")
    p.add_argument("--filament-diameter", type=float, default=1.75, help="For flow-derived widths")
    p.add_argument("--fallback-width", type=float, default=.42)
    p.add_argument("--fallback-height", type=float, default=.2)
    p.add_argument("--colors", help="Comma-separated RRGGBB values in slot order")
    p.add_argument("--finishes", default="pla", help="pla, matte or silk. One value or one per slot")
    p.add_argument("--detail", nargs=3, type=float, metavar=("X", "Y", "WIDTH"),
                   help="Macro center relative to the print center (+Y up) and field width in mm")
    p.add_argument("--detail-angle", nargs=2, type=float, default=None,
                   metavar=("AZIMUTH", "ELEVATION"),
                   help="Macro camera in degrees from front toward right and above the bed (15–85)")
    p.add_argument("--focus-z", type=float, metavar="Z", help="Aim --detail at this absolute Z in mm")
    p.add_argument("--look", choices=["studio", "sunset", "paper"], default="studio")
    p.add_argument("--views", help="Comma-separated hero,plan,detail,alternate,inspect")
    p.add_argument("--pixels", type=int, help="Width in pixels (1500 stills, 1280 reel)")
    p.add_argument("--samples", type=int, help="Cycles samples (56 stills, 24 reel)")
    p.add_argument("--blender", default="blender", help="Blender executable")
    p.add_argument("--blend", action="store_true", help="Also save editable Blender scenes")
    p.add_argument("--render-from-z", type=float, help="Only mesh layers with top Z at or above this mm")
    reel.add_options(p)
    add_arguments(p)
    args = p.parse_args(argv)
    if args.pixels is None:
        args.pixels = 1280 if args.reel else 1500
    if args.samples is None:
        args.samples = 24 if args.reel else 56
    if args.plate < 1 or args.pixels < 64 or args.samples < 1:
        p.error("Use a positive plate number and sample count, and at least 64 pixels.")
    if args.detail and (not all(map(math.isfinite, args.detail)) or args.detail[2] <= 0):
        p.error("Use finite coordinates and a positive detail width.")
    if args.focus_z is not None and (not args.detail or not math.isfinite(args.focus_z)):
        p.error("Use --focus-z with --detail and a finite bed height.")
    if args.detail_angle and (not all(map(math.isfinite, args.detail_angle))
                              or not 15 <= args.detail_angle[1] <= 85):
        p.error("Use a finite azimuth and an elevation of 15 to 85 degrees.")
    if args.render_from_z is not None and not math.isfinite(args.render_from_z):
        p.error("Use a finite Z.")
    reel.validate(args, p)
    args.views = list(dict.fromkeys((args.views or "hero,detail").split(",")))
    if args.detail and "detail" not in args.views:
        p.error("Include detail in --views to use a manual --detail target.")
    if set(args.views) - {"hero", "plan", "detail", "alternate", "inspect"}:
        p.error("Choose hero, plan, detail, alternate or inspect.")
    args.finishes = [s.strip().lower() for s in args.finishes.split(",")]
    if set(args.finishes) - {"pla", "matte", "silk"}:
        p.error("Finishes can be pla, matte or silk.")
    if args.colors:
        args.colors = ["#" + s.strip().lstrip("#") for s in args.colors.split(",")]
        if not all(re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in args.colors):
            p.error("Supply six hexadecimal digits per color.")
    args.out = args.out.resolve()
    return args


def prepare(path, args, scratch, *, line_numbers=None):
    source, plate = resolve_input(path, args, scratch)
    s, info = load(source, plate, args.fallback_width, args.fallback_height, args.filament_diameter,
                   line_numbers=line_numbers)
    print(f"{path.name} · {len(s):,} segments", json.dumps(info["settings"]), flush=True)
    if path == source and any((args.printer, args.nozzle, args.layer_height,
                               args.process, args.filament, args.walls)):
        info["warnings"].append("Rendering existing paths. Slicing options apply only to models.")
    # Center the true bead envelope. Preserve all dimensions across comparisons.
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
    print("Render slots", ", ".join(f"{i+1} {c} {f}" for i, (c, f)
                                    in enumerate(zip(colors, finishes))), flush=True)
    for warning in info["warnings"]:
        print(warning, file=sys.stderr)
    if args.render_from_z is not None:
        keep = s[:, 0] >= args.render_from_z
        s = s[keep]
        if line_numbers is not None:
            line_numbers[:] = array("I", np.asarray(line_numbers, dtype="I")[keep].tobytes())
        if not len(s):
            raise ValueError("No model layers at this height.")
    return s, dict(label=path.stem, colors=colors, finishes=finishes, size=(hi-lo).tolist())


def manual_focus(rows, detail):
    """Locate the highest surface near a manual XY target."""
    x, y, span = detail
    # Put the lens on the feature under the reticle, even if another region is taller.
    start = rows[:, 2:4]
    delta = rows[:, 4:6] - start
    t = np.clip(((np.array([x, y]) - start) * delta).sum(1) / (delta**2).sum(1), 0, 1)
    dist = np.linalg.norm(start + t[:, None] * delta - [x, y], axis=1) - rows[:, 6] / 2
    if dist.min() > .55 * span:
        raise ValueError("The selected detail lies outside the model.")
    local = rows[dist < max(span * .12, dist.min() + .05)]
    return float(local[:, 0].max())


def detail_padding(span, height, angles):
    """Conservative XY extent including the far corners at low angles."""
    az, elevation = map(math.radians, angles)
    c, s = math.cos(elevation), math.sin(elevation)
    # At the focal plane, the half-height is span / (2 * 1.55).
    # Allow vertical parallax and divergence of rays down to the bed.
    slope = 36 / (2 * 1.55 * 123)
    depth = (span / (2 * 1.55) + height * (c + slope * s)) / (s - slope * c)
    width = span / 2 + (depth * c + height * s) * 18 / 123
    along = np.abs([math.sin(az), math.cos(az)])
    return along * depth + along[::-1] * width + .25 * span


def render(rows, cfg, args, num, tmp):
    if len(args.views) == 1 and args.views[0] in cfg["macros"]:
        frame = cfg["macros"][args.views[0]]
        # Pad beyond the visible frustum so off-camera strands can cast shadows.
        x, y, span = frame["detail"]
        low = np.minimum(rows[:, 2:4], rows[:, 4:6]) - rows[:, 6:7] / 2
        high = np.maximum(rows[:, 2:4], rows[:, 4:6]) + rows[:, 6:7] / 2
        pad = detail_padding(span, cfg["bounds"][2], frame["detail_angle"])
        rows = rows[np.all((high >= [x, y] - pad) & (low <= [x, y] + pad), axis=1)]
    if len(rows) > 600_000:
        if args.reel:
            raise ValueError("Reels support up to 600,000 model segments. Choose a smaller print.")
        raise ValueError("Large mesh. Try --views detail with --detail X Y WIDTH or --render-from-z.")
    if args.reel:
        cfg["reel"] = dict(frames=round(args.seconds * args.fps), tip=not args.no_tip, folder=str(tmp))
        if args.camera_plan:
            job = cfg["reel"]
            job["plan"] = camera.read_frames(args.camera_plan, rows, job["frames"], job["tip"])
            if args.optics:
                job["optics"] = camera.compile_worker(tmp, args.pixels, args.samples)
    shots = {} if args.reel else {k: str(args.out / f"{num:02}-{k}.png") for k in args.views}
    cfg.update(shots=shots, samples=args.samples, pixels=args.pixels, look=args.look,
               blend=str(args.out / f"{num:02}.blend") if args.blend else None)
    np.save(tmp / "rows.npy", rows)
    (tmp / "job.json").write_text(json.dumps(cfg, allow_nan=False), encoding="utf-8")
    subprocess.run([args.blender, "--background", "--factory-startup", "--disable-autoexec",
                    "--python-exit-code", "1", "-P", str(HERE / "render.py"), "--",
                    str(tmp / "rows.npy"), str(tmp / "job.json")], check=True)
    if args.reel:
        reel.encode(args, tmp, cfg["reel"]["frames"], cfg["reel"].get("optics"))
    for output in shots.values():
        if not Path(output).is_file():
            raise ValueError(f"Blender did not produce {output}.")
        print(output)


def run(args):
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        raise ValueError("Choose a new or empty output directory to protect earlier renders.")
    if not shutil.which(args.blender):
        raise ValueError("Set --blender to a local Blender executable.")
    if args.reel:
        args.ffmpeg = reel.encoder(args)
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        lines = array("I")
        jobs = [prepare(path, args, tmp / str(i), line_numbers=lines if i == 0 else None)
                for i, path in enumerate(args.inputs)]
        xy = np.max([cfg["size"] for _, cfg in jobs], axis=0)
        bottom = min(float((s[:, 0] - s[:, 7]).min()) for s, _ in jobs)
        top = max(float(s[:, 0].max()) for s, _ in jobs)
        bounds = [*xy.tolist(), top - bottom]
        # Scout once. Reuse the exact subject, camera and focus across comparisons.
        wanted = [v for v in args.views if v in ("detail", "alternate", "inspect")]
        if args.camera_plan:
            wanted = []
        macros = {}
        if args.detail and "detail" in wanted:
            focus = manual_focus(jobs[0][0], args.detail)
            if args.focus_z is not None:
                focus = args.focus_z
                if not bottom <= focus <= top:
                    raise ValueError("Choose a focus height within the rendered layers.")
            macros["detail"] = dict(detail=args.detail, focus=focus,
                                    detail_angle=args.detail_angle or [-7., 46.])
        if set(wanted) - macros.keys():
            choices = scout(jobs[0][0], bounds, None if args.detail else args.detail_angle)
            macros.update({k: choices[k] for k in wanted if k not in macros})
        for name, frame in macros.items():
            x, y, width = frame["detail"]
            az, el = frame["detail_angle"]
            reason = ""
            if "cue" in frame:
                reason = (f" · {frame['cue']} · first input G-code line {lines[frame['segment']]} · "
                          f"slot {frame['slot']}, layer top {frame['top']:.3f} mm, "
                          f"width {frame['width']:.3f} mm")
            print(f"{name}{reason} · --detail {x:.4f} {y:.4f} {width:.4f} "
                  f"--focus-z {frame['focus']:.4f} --detail-angle {az:g} {el:g}", flush=True)
        args.out.mkdir(parents=True, exist_ok=True)
        for num, (rows, cfg) in enumerate(jobs, 1):
            cfg.update(bounds=bounds, bottom=bottom, mid=(top+bottom)/2,
                       scale=max(bounds), macros=macros)
            render(rows, cfg, args, num, tmp)


if __name__ == "__main__":
    try:
        run(parse_args(sys.argv[1:]))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Print Proof — {exc}")
