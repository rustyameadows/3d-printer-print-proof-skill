"""A data-only camera track, independent of the subject or editorial timing."""
import json
import math
from pathlib import Path
import subprocess

import numpy as np

from reel import tip_at

DEFAULTS = dict(cut=0, lens=85., roll=0., tip=False, lift=0., focus=0.,
                dof=.016, light=1.2, gain=1., sweep=-1.)
REQUIRED = {"target", "span", "mm", "az", "el"}


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def read_frames(path, rows, count, show_tip):
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or len(raw) != count:
        raise ValueError(f"Camera plan should be a JSON array of {count} frames.")
    d = np.r_[0., np.cumsum(np.linalg.norm(rows[:, 4:6] - rows[:, 2:4], axis=1))]
    gaps = np.linalg.norm(rows[1:, 2:4] - rows[:-1, 4:6], axis=1) >= 1e-5
    runs = np.cumsum(np.r_[True, gaps | np.any(rows[1:, :2] != rows[:-1, :2], axis=1)])
    frames = []
    for n, entry in enumerate(raw):
        label = f"Camera frame {n}"
        if not isinstance(entry, dict) or not REQUIRED <= entry.keys():
            raise ValueError(f"{label} needs mm, span, az, el and target.")
        unknown = entry.keys() - REQUIRED - DEFAULTS.keys()
        if unknown:
            raise ValueError(f"{label} has unknown fields {sorted(unknown)}.")
        f = DEFAULTS | entry
        point = f["target"]
        if not isinstance(point, list) or len(point) != 3 or not all(map(_finite, point)):
            raise ValueError(f"{label} needs three finite target coordinates.")
        if (type(f["tip"]) is not bool or type(f["cut"]) is not int
                or not all(_finite(v) for k, v in f.items() if k not in ("target", "tip"))):
            raise ValueError(f"{label} needs numeric settings, a boolean tip and an integer cut.")
        if (not 0 < f["el"] <= 90 or not 1 <= f["lens"] <= 5000 or f["span"] <= 0
                or min(f["lift"], f["dof"]) < 0 or f["gain"] <= 0
                or f["focus"] + f["span"] * f["lens"] / 36 <= 0):
            raise ValueError(f"{label} has invalid camera settings.")
        at = f["mm"]
        if not 0 < at <= d[-1]+1e-6 or (frames and at < frames[-1]["mm"]):
            raise ValueError(f"{label} needs increasing or held path length in (0, {d[-1]}].")
        i, xy = tip_at(rows, d, min(at, d[-1]))
        f.update(i=i, xy=xy.tolist(), fraction=float((min(at, d[-1])-d[i])/(d[i+1]-d[i])),
                 tip=show_tip and f["tip"])
        if frames and f["tip"] and frames[-1]["tip"] and f["cut"] == frames[-1]["cut"]:
            if runs[i] != runs[frames[-1]["i"]]:
                raise ValueError(f"{label} tracks across travel. Cut away or hide the tip during skips.")
        frames.append(f)
    return frames


def compile_worker(folder, pixels, samples):
    """Opt-in Linux worker. Build only from the bundled source, in private scratch."""
    width = 32 * math.ceil(pixels * (1 if samples < 12 else 1.5 if samples < 24 else 2) / 32)
    if width > 16384:
        raise ValueError("Supersampled film width exceeds 16384 pixels.")
    try:
        subprocess.run(["g++", "-std=c++20", "-O3", "-march=native", "-fopenmp",
                        str(Path(__file__).with_name("optics.cpp").resolve()),
                        "-l:libembree4.so.4", "-o", str(folder / "optics")], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("Optics needs g++ and Embree 4 headers and runtime. "
                         "Omit --optics for Cycles with the same camera plan.") from exc
    return width


def export_mesh(out, start, slot, mesh, data, owners):
    """Store each triangle with its originating move, including the rounded ends."""
    v, q, t, _, flow, tangent = data
    normals = np.empty_like(v)
    mesh.vertices.foreach_get("normal", normals.ravel())
    faces = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]], t])
    quads, caps = owners
    source = np.concatenate([quads, quads, caps])
    order = np.argsort(source, kind="stable")
    np.array([start, int(source.max())+1, slot, len(v), len(faces)], "i4").tofile(out)
    np.column_stack([v, normals, flow, tangent]).astype("f4", copy=False).tofile(out)
    faces[order].astype("u4").tofile(out)
    (source[order]+start).astype("i4").tofile(out)


def render_optics(rows, cfg, model, rgb):
    import bpy
    job = cfg["reel"]
    folder = Path(job["folder"])
    width = job["optics"]
    cfg["compact"] = False
    rows.astype("f4").tofile(folder / "r.dat")
    changes = np.flatnonzero(np.any(rows[1:, :2] != rows[:-1, :2], axis=1)) + 1
    bounds = np.r_[0, changes, len(rows)]
    with (folder / "mesh.dat").open("wb") as out:
        for a, b in zip(bounds, bounds[1:]):
            ob = model(rows[a:b], cfg, export=(out, a, int(rows[a, 1])))
            mesh = ob.data
            mats = list(mesh.materials)
            bpy.data.objects.remove(ob, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            for m in mats:
                bpy.data.materials.remove(m)
    records = [[len(cfg["colors"]), float(np.median(rows[:, 6]))]]
    for color, finish in zip(cfg["colors"], cfg["finishes"]):
        records.append([*rgb(color)[:3], ["pla", "matte", "silk"].index(finish)])
    for frame, f in enumerate(job["plan"]):
        records.append([frame, width, width*9//16, f["i"], f["fraction"], int(f["tip"]),
                        *f["target"], f["span"], f["az"], f["el"], f["roll"], f["dof"],
                        f["light"], f["gain"], f["focus"], f["cut"], f["sweep"], f["lift"], f["lens"]])
    script = "".join(" ".join(map(str, record)) + "\n" for record in records)
    subprocess.run([str(folder / "optics")], cwd=folder, input=script, text=True, check=True)
