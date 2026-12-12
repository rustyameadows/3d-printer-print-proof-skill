"""Sweep compressed filament along the slicer's centerlines in millimeters."""

from collections import defaultdict
from math import ceil, floor

import numpy as np


def wall_contact(rows, direction, lengths):
    """Estimate squeeze on the left and right of each printed segment.

    Probe the midpoint against nearby, nearly parallel passes. A folded
    return can press against the same strand. Separate layers cannot.
    """
    result = np.zeros((len(rows), 2))
    typical = 2 * float(np.median(rows[:, 6]))
    breaks = np.flatnonzero(np.diff(rows[:, 0])) + 1
    for layer in np.split(np.arange(len(rows)), breaks):
        # Bound the sample count even on a layer with very long strokes.
        pitch = max(typical, lengths[layer].sum() / 300_000)
        index = defaultdict(list)
        for i in layer:
            x, y, u, v = rows[i, 2:6]
            n = min(1024, max(1, ceil(lengths[i] / pitch)))
            for j in range(n):
                t = (j + .5) / n
                key = floor((x + t*(u-x)) / pitch), floor((y + t*(v-y)) / pitch)
                cell = index[key]
                # Bound work even for dense arc tessellations.
                if len(cell) < 32 and (not cell or cell[-1] != i):
                    cell.append(i)
        for i in layer:
            _, _, x, y, u, v, w, h = rows[i]
            a, b = (x+u)*.5, (y+v)*.5
            dx, dy = direction[i]
            k, l = floor(a/pitch), floor(b/pitch)
            for r in range(k-1, k+2):
                for s in range(l-1, l+2):
                    for j in index.get((r, s), ()):
                        if i == j:
                            continue
                        ex, ey = direction[j]
                        alignment = dx*ex + dy*ey
                        if abs(alignment) < .92:
                            continue
                        px, py = a - rows[j, 2], b - rows[j, 3]
                        if not 0 <= px*ex + py*ey <= lengths[j]:
                            continue
                        dist = px*ey - py*ex
                        gap = abs(dist) - .5 * (w + rows[j, 6])
                        if gap < 0 and abs(dist) > .30 * min(w, rows[j, 6]):
                            side = int(dist * alignment < 0)
                            result[i, side] = max(result[i, side], min(1., -gap / (.15*h)))
    return result


def section(diameter, thick, compact=False):
    """Cross-section of a bead pressed between the nozzle and previous layer.

    The shoulder radius follows layer height. A wider path gains more flat
    contact area, while a narrow path approaches an ellipse. Dimensions refer
    to the actual outer envelope, including the rounded shoulders.
    """
    half = diameter[:, None] * .5
    depth = thick[:, None] * .5
    radius = np.minimum(half * .92, depth * .97)
    land = half - radius
    # The nozzle leaves a slight crown and a broad, nearly flat weld below.
    if compact:
        dx = np.array([1, .85, .36, 0])
        dy = np.array([0, .69, .95, .986])
    else:
        dx = np.array([1, .972, .872, .649, .322, 0])
        dy = np.array([0, .35, .66, .866, .952, .986])
    shoulder = land + radius * dx
    upper = np.broadcast_to(dy, shoulder.shape)
    if not compact:
        shoulder = np.hstack((shoulder, .54 * land))
        upper = np.hstack((upper, np.full_like(land, .997)))
    lower = land + radius * [.92, .695, .286]
    x = np.hstack((shoulder, land*0, -shoulder[:, ::-1],
                   -lower, land*0, lower[:, ::-1]))
    y = np.hstack((upper, np.ones_like(land), upper[:, ::-1],
                   np.broadcast_to([-.62, -.91, -.995, -1, -.995, -.91, -.62],
                                   (len(land), 7))))
    return x, y * depth


def sweep(rows, compact=False, *, owners=None):
    """Return vertices, quads, triangles, face slots and two vertex attributes.

    The flow attribute stores longitudinal and transverse distances plus a
    strand key. The tangent attribute aligns specular highlights with bends.
    """
    if not len(rows):
        raise ValueError("No extrusion paths.")
    z, tool, width, h = rows[:, 0], rows[:, 1], rows[:, 6], rows[:, 7]
    start, end = rows[:, 2:4], rows[:, 4:6]
    direction = end - start
    lengths = np.linalg.norm(direction, axis=1)
    if np.any(lengths <= 0) or np.any(width <= 0) or np.any(h <= 0):
        raise ValueError("Bead dimensions and segment lengths must be positive.")
    direction /= lengths[:, None]
    normal = direction[:, ::-1] * [-1, 1]
    joined = ((tool[1:] == tool[:-1]) & (z[1:] == z[:-1]) & (h[1:] == h[:-1])
              & (np.linalg.norm(start[1:] - end[:-1], axis=1) < 1e-5)
              & ((direction[1:] * direction[:-1]).sum(1) > .423))
    first, last = np.flatnonzero(np.r_[True, ~joined]), np.flatnonzero(np.r_[~joined, True])
    # Weld a closed loop instead of leaving two overlapping end caps at its seam.
    closed = ((last - first >= 2) & (np.linalg.norm(start[first] - end[last], axis=1) < 1e-5)
              & ((direction[first] * direction[last]).sum(1) > .423))
    loop_ends = last[closed]
    prev = np.r_[np.flatnonzero(joined), loop_ends]
    nxt = np.r_[np.flatnonzero(joined) + 1, first[closed]]
    first, last = first[~closed], last[~closed]
    left, w = normal.copy(), width.copy()
    miter = normal[prev] + normal[nxt]
    left[nxt] = miter / (miter * normal[prev]).sum(1)[:, None]
    w[nxt] = (width[prev] + width[nxt]) / 2
    contact = wall_contact(rows, direction, lengths)
    start_pressure = contact.copy()
    start_pressure[nxt] = (contact[prev] + contact[nxt]) * .5

    # Physical coordinates for the shader. A separate deterministic phase
    # decorrelates the surface grain of neighboring lines, even on solid fills.
    path = np.cumsum(np.r_[True, ~joined]) - 1
    run = np.cumsum(lengths) - lengths
    distance = run - run[np.r_[True, ~joined]][path]
    # A closing edge must not interpolate a whole loop of noise in one face.
    loop_length = np.full(len(closed), np.inf)
    loop_length[closed] = distance[loop_ends] + lengths[loop_ends]
    distance = np.minimum(distance, loop_length[path] - distance)
    phase = np.mod((path + 1) * .61803398875, 1.) * 103.
    vertices, flow, tangents = [], [], []
    quads, triangles, materials, tip_tools = [], [], [], []
    q_sources, t_sources = [], []
    cursor = 0

    def add(points, tex, tangent):
        nonlocal cursor
        vertices.append(points.reshape(-1, 3).astype(np.float32))
        flow.append(tex.reshape(-1, 3).astype(np.float32))
        tangents.append(np.broadcast_to(tangent, points.shape).reshape(-1, 3).astype(np.float32))
        ids = np.arange(cursor, cursor + len(vertices[-1]), dtype=np.int32)
        cursor += len(ids)
        return ids.reshape(points.shape[:-1])

    def ring(xy, n, diameter, top, thick, at, key, squeeze, factor=1.0):
        tx, tz = section(diameter, thick, compact)
        # Press the upper shoulder against a neighboring bead. Raise the
        # contact surface inside the width envelope, leaving air gaps open.
        pressure = np.where(tx > 0, squeeze[:, :1], squeeze[:, 1:])
        depth = .5 * thick[:, None]
        tz += np.where(tz > 0, .58 * pressure * (depth - tz), 0.)
        # A little variation in the transition from the nozzle flat to the
        # skirt. Preserve the center, width, nominal Z and bottom plane.
        fraction = tx / (.5 * diameter[:, None])
        drift = np.sin(key[:, None] * 11. + at[:, None] * 2.85 + fraction)
        relief = .078 + .067 * drift
        tz -= (tz > 0.) * thick[:, None] * relief * fraction**2 * (1. - fraction**2)
        # Let the curved edges of each layer relax slightly differently.
        # Both the outside of the bead and its center stay fixed.
        tx += .12 * drift * np.minimum(depth, diameter[:, None] * .25) * np.sin(np.pi*fraction)
        tx *= factor
        xy = xy[:, None, :] + tx[:, :, None] * n[:, None, :]
        # The last dab has a pressed top and a rounded footprint.
        zz = (top - thick * .5)[:, None] + (1 - (1-factor)**2) * tz
        strand = np.stack(np.broadcast_arrays(at[:, None], tx, key[:, None]), axis=2)
        tangent = np.column_stack((n[:, 1], -n[:, 0], np.zeros(len(n))))
        tangent /= np.linalg.norm(tangent, axis=1)[:, None]
        return add(np.dstack((xy, zz)), strand, tangent[:, None, :])

    def stitch(a, b, slots):
        quads.append(np.stack((a, np.roll(a, -1, 1), np.roll(b, -1, 1), b), axis=-1)
                     .reshape(-1, 4))
        materials.append(np.repeat(slots.astype(np.int32), a.shape[1]))

    a = ring(start, left, w, z, h, distance, phase, start_pressure)
    b = np.empty_like(a)
    b[prev] = a[nxt]
    b[last] = ring(end[last], normal[last], width[last], z[last], h[last],
                   distance[last] + lengths[last], phase[last], contact[last])
    stitch(a, b, tool)
    if owners is not None:
        q_sources.append(np.repeat(np.arange(len(rows)), a.shape[1]))
    for mask, points, ids, sign in [(first, start, a, -1), (last, end, b, 1)]:
        rim = ids[mask]
        p, n, d = points[mask], normal[mask], width[mask]
        along = sign * .5 * d[:, None] * direction[mask]
        at = distance[mask] + (lengths[mask] if sign > 0 else 0.)
        # Round the tips within a half-width of each open end.
        for angle in ([.66, 1.17] if compact else [.48, .86, 1.18, 1.39]):
            tip = ring(p + np.sin(angle) * along, n, d, z[mask], h[mask],
                       at + sign * .5 * d * np.sin(angle), phase[mask],
                       contact[mask] * np.cos(angle), np.cos(angle))
            stitch(rim, tip, tool[mask]) if sign > 0 else stitch(tip, rim, tool[mask])
            if owners is not None:
                q_sources.append(np.repeat(mask, rim.shape[1]))
            rim = tip
        pole = add(np.column_stack((p + along, z[mask] - h[mask] / 2)),
                   np.column_stack((at + sign * .5*d, np.zeros(len(d)), phase[mask])),
                   np.column_stack((direction[mask], np.zeros(len(d)))))
        if sign < 0:
            rim = rim[:, ::-1]
        triangles.append(np.stack((rim, np.roll(rim, -1, 1),
                                    np.broadcast_to(pole[:, None], rim.shape)), axis=-1)
                         .reshape(-1, 3))
        tip_tools.append(np.repeat(tool[mask].astype(np.int32), rim.shape[1]))
        if owners is not None:
            t_sources.append(np.repeat(mask, rim.shape[1]))
    if owners is not None:
        owners.extend((np.concatenate(q_sources), np.concatenate(t_sources)))
    return tuple(np.concatenate(data) for data in
                 (vertices, quads, triangles, materials + tip_tools, flow, tangents))
