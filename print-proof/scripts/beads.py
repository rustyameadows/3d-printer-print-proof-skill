"""Sweep compressed filament along the slicer's centerlines in millimeters."""

import numpy as np


def section(diameter, thick, compact=False):
    """Cross-section of a bead pressed between the nozzle and previous layer.

    The shoulder radius follows layer height. A wider path gains more flat
    contact area, while a narrow path approaches an ellipse. Dimensions refer
    to the actual outer envelope, including the rounded shoulders.
    """
    half = diameter[:, None] * .5
    depth = thick[:, None] * .5
    radius = np.minimum(half * .94, depth)
    land = half - radius
    # The nozzle leaves a slight crown and a broad, nearly flat weld below.
    if compact:
        dx = np.array([1, .79, .32, 0])
        dy = np.array([0, .61, .92, .973])
    else:
        dx = np.array([1, .958, .821, .585, .306, 0])
        dy = np.array([0, .313, .596, .800, .921, .975])
    shoulder = land + radius * dx
    upper = np.broadcast_to(dy, shoulder.shape)
    if not compact:
        shoulder = np.hstack((shoulder, .54 * land))
        upper = np.hstack((upper, np.full_like(land, .997)))
    lower = land + radius * [.855, .515, .145]
    x = np.hstack((shoulder, land*0, -shoulder[:, ::-1],
                   -lower, land*0, lower[:, ::-1]))
    y = np.hstack((upper, np.ones_like(land), upper[:, ::-1],
                   np.broadcast_to([-.56, -.893, -.99, -1, -.99, -.893, -.56],
                                   (len(land), 7))))
    return x, y * depth


def sweep(rows, compact=False):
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
    cursor = 0

    def add(points, tex, tangent):
        nonlocal cursor
        vertices.append(points.reshape(-1, 3).astype(np.float32))
        flow.append(tex.reshape(-1, 3).astype(np.float32))
        tangents.append(np.broadcast_to(tangent, points.shape).reshape(-1, 3).astype(np.float32))
        ids = np.arange(cursor, cursor + len(vertices[-1]), dtype=np.int32)
        cursor += len(ids)
        return ids.reshape(points.shape[:-1])

    def ring(xy, n, diameter, top, thick, at, key, factor=1.0):
        tx, tz = section(diameter, thick, compact)
        # Minute ridges where the nozzle's flat meets the rounded shoulder.
        # Vary the shoulder profile by strand while keeping the outer
        # diameter, layer contact plane and nominal height unchanged.
        fraction = tx / (.5 * diameter[:, None])
        pressure = .5 + .5 * np.sin(key[:, None] * 11. + at[:, None] * 2.85)
        relief = .045 + .06 * pressure
        tz -= (tz > 0.) * thick[:, None] * relief * (fraction**2) * (1. - fraction**2)
        tx *= factor
        xy = xy[:, None, :] + tx[:, :, None] * n[:, None, :]
        zz = (top - thick * .5)[:, None] + factor * tz
        strand = np.stack(np.broadcast_arrays(at[:, None], tx, key[:, None]), axis=2)
        tangent = np.column_stack((n[:, 1], -n[:, 0], np.zeros(len(n))))
        tangent /= np.linalg.norm(tangent, axis=1)[:, None]
        return add(np.dstack((xy, zz)), strand, tangent[:, None, :])

    def stitch(a, b, slots):
        quads.append(np.stack((a, np.roll(a, -1, 1), np.roll(b, -1, 1), b), axis=-1)
                     .reshape(-1, 4))
        materials.append(np.repeat(slots.astype(np.int32), a.shape[1]))

    a = ring(start, left, w, z, h, distance, phase)
    b = np.empty_like(a)
    b[prev] = a[nxt]
    b[last] = ring(end[last], normal[last], width[last], z[last], h[last],
                   distance[last] + lengths[last], phase[last])
    stitch(a, b, tool)
    for mask, points, ids, sign in [(first, start, a, -1), (last, end, b, 1)]:
        rim = ids[mask]
        p, n, d = points[mask], normal[mask], width[mask]
        along = sign * .5 * d[:, None] * direction[mask]
        at = distance[mask] + (lengths[mask] if sign > 0 else 0.)
        # Round the tips within a half-width of each open end.
        for angle in ([.66, 1.17] if compact else [.48, .86, 1.18, 1.39]):
            tip = ring(p + np.sin(angle) * along, n, d, z[mask], h[mask],
                       at + sign * .5 * d * np.sin(angle), phase[mask], np.cos(angle))
            stitch(rim, tip, tool[mask]) if sign > 0 else stitch(tip, rim, tool[mask])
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
    return tuple(np.concatenate(data) for data in
                 (vertices, quads, triangles, materials + tip_tools, flow, tangents))
