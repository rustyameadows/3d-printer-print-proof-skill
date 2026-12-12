"""Sweep a flattened bead along planar extrusion moves. All units are mm."""

import numpy as np

# Normalized section. The crown is shallow, with a round shoulder on each side.
_PROFILE = np.array([
    (1, 0), (.965, .49), (.84, .825), (.62, .95), (.34, .988), (0, 1),
    (-.34, .988), (-.62, .95), (-.84, .825), (-.965, .49), (-1, 0),
    (-.925, -.65), (-.65, -.93), (0, -1), (.65, -.93), (.925, -.65)
])


def sweep(rows, compact=False):
    """Return vertices, quads, triangles and a tool index per face (quads first).

    Adjacent spans share a mitered section. Start a fresh capped strand on
    reversals, corners over 65 degrees, or changes in height or material.
    """
    z, tool, x0, y0, x1, y1, width, h = rows.T
    start, end = rows[:, 2:4], rows[:, 4:6]
    direction = end - start
    lengths = np.linalg.norm(direction, axis=1)
    if not len(rows) or np.any(lengths <= 0):
        raise ValueError("Sweep needs nonempty paths with nonzero length.")
    direction /= lengths[:, None]
    normal = direction[:, ::-1] * [-1, 1]
    joined = ((tool[1:] == tool[:-1]) & (z[1:] == z[:-1]) & (h[1:] == h[:-1])
              & (np.linalg.norm(start[1:] - end[:-1], axis=1) < 1e-5)
              & ((direction[1:] * direction[:-1]).sum(1) > .423))
    first, last = np.r_[True, ~joined], np.r_[~joined, True]
    miter = normal[1:] + normal[:-1]
    miter /= np.maximum((miter * normal[:-1]).sum(1), 1)[:, None]
    left, w = normal.copy(), width.copy()
    left[1:][joined] = miter[joined]
    w[1:][joined] = ((width[1:] + width[:-1]) / 2)[joined]

    profile = _PROFILE[[0, 2, 3, 5, 7, 8, 10, 11, 13, 15]] if compact else _PROFILE
    sides = len(profile)
    vertices, quads, triangles, materials, tip_tools = [], [], [], [], []
    cursor = 0

    def add(points):
        nonlocal cursor
        vertices.append(points.reshape(-1, 3).astype(np.float32))
        ids = np.arange(cursor, cursor + len(vertices[-1]), dtype=np.int32)
        cursor += len(ids)
        return ids.reshape(points.shape[:-1])

    def ring(xy, n, diameter, top, thick, factor=1.0):
        xy = xy[:, None, :] + ((.5 * factor * diameter[:, None] * profile[:, 0])
                               [:, :, None] * n[:, None, :])
        zz = top[:, None] + .5 * thick[:, None] * (factor * profile[:, 1] - 1)
        return add(np.concatenate((xy, zz[:, :, None]), axis=2))

    def stitch(a, b, slots):
        quads.append(np.stack((a, np.roll(a, -1, 1), np.roll(b, -1, 1), b), axis=-1)
                     .reshape(-1, 4))
        materials.append(np.repeat(slots.astype(np.int32), sides))

    a = ring(start, left, w, z, h)
    b = np.empty_like(a)
    b[~last] = a[~first]
    b[last] = ring(end[last], normal[last], width[last], z[last], h[last])
    stitch(a, b, tool)
    for mask, points, ids, sign in [(first, start, a, -1), (last, end, b, 1)]:
        prev = ids[mask]
        p, n, d = points[mask], normal[mask], width[mask]
        along = sign * .5 * d[:, None] * direction[mask]
        for angle in ([.65, 1.15] if compact else [.43, .82, 1.20]):
            nxt = ring(p + np.sin(angle) * along, n, d, z[mask], h[mask], np.cos(angle))
            if sign == 1:
                stitch(prev, nxt, tool[mask])
            else:
                stitch(nxt, prev, tool[mask])
            prev = nxt
        pole = add(np.column_stack((p + along, z[mask] - h[mask] / 2)))
        rim = prev if sign == 1 else prev[:, ::-1]
        triangles.append(np.stack((rim, np.roll(rim, -1, 1),
                                    np.broadcast_to(pole[:, None], rim.shape)), axis=-1)
                         .reshape(-1, 3))
        tip_tools.append(np.repeat(tool[mask].astype(np.int32), sides))
    return (np.concatenate(vertices), np.concatenate(quads), np.concatenate(triangles),
            np.concatenate(materials + tip_tools))
