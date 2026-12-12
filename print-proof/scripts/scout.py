"""Choose macro cameras on exposed toolpaths. No mesh or Blender pass needed."""

import math
from typing import NamedTuple

import numpy as np


class Frame(NamedTuple):
    score: float
    center: np.ndarray
    angles: tuple
    cue: str
    segment: int
    span: float


def samples(rows, pitch):
    """Sample by distance, retaining short paths and their actual turn locations."""
    delta = rows[:, 4:6] - rows[:, 2:4]
    length = np.linalg.norm(delta, axis=1)
    direction = delta / length[:, None]
    # Put a corner on the next segment only if the extrusions actually meet.
    joined = ((rows[:-1, :2] == rows[1:, :2]).all(1) &
              (np.linalg.norm(rows[:-1, 4:6] - rows[1:, 2:4], axis=1) < 1e-5))
    cosine = (direction[:-1] * direction[1:]).sum(1)
    turn = np.r_[False, joined & (cosine < .5)]
    count = np.ceil(length / max(pitch * .52, length.sum() / 700_000)).astype(int)
    index = np.repeat(np.arange(len(rows)), count)
    step = np.arange(len(index)) - (np.cumsum(count) - count)[index]
    xy = rows[index, 2:4] + delta[index] * ((step + .5) / count[index])[:, None]
    xyz = np.column_stack((xy, rows[index, 0] - .5 * rows[index, 7]))
    return xyz, index, direction, turn[index] & (step == 0)


def project(xyz, pitch, azimuth, elevation):
    """Coarse orthographic depth buffer. Keep one frontmost sample per cell."""
    a, e = map(math.radians, (azimuth, elevation))
    x, y, z = xyz.T
    u = x * math.cos(a) + y * math.sin(a)
    front = x * math.sin(a) - y * math.cos(a)
    v = z * math.cos(e) - front * math.sin(e)
    depth = z * math.sin(e) + front * math.cos(e)
    i = np.floor((u - u.min()) / pitch).astype(int)
    j = np.floor((v - v.min()) / pitch).astype(int)
    shape = (j.max()+1, i.max()+1)
    key = j * shape[1] + i
    buffer = np.full(shape, -np.inf)
    np.maximum.at(buffer.ravel(), key, depth)
    visible = np.flatnonzero(depth == buffer.ravel()[key])
    # Resolve ties to a single index without sorting the entire cloud.
    ids = np.full(shape, -1, dtype=int)
    np.maximum.at(ids.ravel(), key[visible], visible)
    return ids, buffer


def recessed(window, depth, span):
    """A sightline through a small opening can land deep in an unlit cavity."""
    nearer = np.count_nonzero(window > depth + .75 * span)
    return nearer > .3 * np.count_nonzero(np.isfinite(window))


def candidates(rows, data, projection, pitch, span, width, angles, technical):
    """Evaluate framing, visible relief and line direction in sliding image windows."""
    xyz, index, direction, turn = data
    ids, depth = projection
    j, i = np.where(ids >= 0)
    idx = ids[j, i]
    path = index[idx]
    z, tool, w = rows[path, 0], rows[path, 1], rows[path, 6]
    # Evaluate one candidate per small block, keeping interesting anchors.
    r = max(2, round(span / (2 * pitch)))
    h = max(1, round(r / 1.55))
    step = max(1, r // 5)
    stride = ids.shape[1] // step + 1
    key = (j // step) * stride + i // step
    # Avoid focusing through a sampling hole on a far wall. Favour the near
    # edge at an occlusion, preserving foreground silhouettes.
    padded = np.pad(depth, 1, constant_values=-np.inf)
    nearest = np.maximum.reduce([padded[j+a, i+b] for a in range(3) for b in range(3)])
    exposed = nearest - depth[j, i] < 3 * pitch
    sharp = turn[idx]
    thin = w < width * .86
    priority = 2 * sharp + thin if technical else np.zeros_like(path)
    priority = np.where(exposed, priority, -2)
    best = np.full(key.max()+1, -1, dtype=int)
    np.maximum.at(best, key, priority)
    choices = np.full_like(best, -1)
    win = np.flatnonzero(priority == best[key])
    np.maximum.at(choices, key[win], win)
    p = choices[choices >= 0]
    y0, y1 = np.maximum(j[p]-h, 0), np.minimum(j[p]+h+1, ids.shape[0])
    x0, x1 = np.maximum(i[p]-r, 0), np.minimum(i[p]+r+1, ids.shape[1])

    # A summed-area table keeps the cost independent of the crop width.
    def total(values):
        buf = np.zeros((ids.shape[0]+1, ids.shape[1]+1))
        buf[j+1, i+1] = values
        buf = buf.cumsum(0).cumsum(1)
        return buf[y1, x1] - buf[y0, x1] - buf[y1, x0] + buf[y0, x0]

    n = total(1)
    fill = n / ((2*r+1)*(2*h+1))
    # Double the angle so parallel return strokes read as one direction.
    dx, dy = direction[path].T
    sweep = 1 - np.hypot(total(dx*dx - dy*dy), total(2*dx*dy)) / n
    relief = np.sqrt(np.maximum(0, total(z*z)/n - (total(z)/n)**2))
    # Changes in depth slope pick out shoulders, folds and stepped edges.
    # Ignore empty neighbours, so the silhouette alone cannot win.
    bends = np.zeros_like(depth)
    for image, out in ((depth, bends), (depth.T, bends.T)):
        with np.errstate(invalid='ignore'):
            change = np.abs(np.diff(image, n=2, axis=1))
        out[:, 1:-1] += np.where(np.isfinite(change), np.minimum(change/pitch, 2), 0)
    facets = total(bends[j, i]) / n
    mix = np.zeros_like(n)
    for slot in np.unique(tool):
        fraction = total(tool == slot) / n
        mix += fraction * (1 - fraction)
    # Prefer a substantial subject, with room for a little negative space.
    score = (1.55 * np.minimum(fill / .78, 1) - .55 * np.maximum(fill-.90, 0)
             + .64 * np.minimum(sweep * 1.55, 1)
             + .78 * np.minimum(relief / (.084 * span), 1)
             + .60 * np.minimum(facets / 1.3, 1) + 1.65 * mix)
    if technical:
        score = (.48 * score + .85 * sharp[p] + .7 * thin[p]
                 + .55 * np.minimum(total(sharp)/5, 1) + .35 * np.minimum(total(thin)/12, 1))
    else:
        # Raking views give layer edges a long highlight.
        score += .17 * math.cos(math.radians(angles[1]))
    # Strongest frames from several distinct patches of this projection.
    picks = []
    for _ in range(min(8, len(p))):
        k = int(score.argmax())
        if not np.isfinite(score[k]):
            break
        q = p[k]
        a = int(path[q])
        if technical and sharp[q]:
            cue = "tight turn"
        elif technical and thin[q]:
            cue = "narrow pass"
        elif mix[k] > .16:
            cue = "filament boundary"
        elif sweep[k] > .32:
            cue = "changing line direction"
        else:
            cue = "layer contours"
        window = depth[y0[k]:y1[k], x0[k]:x1[k]]
        penalty = 4. if recessed(window, depth[j[q], i[q]], span) else 0.
        picks.append(Frame(score[k] - penalty, xyz[idx[q]], tuple(angles), cue, a, span))
        score[(abs(j[p]-j[q]) < h) & (abs(i[p]-i[q]) < r)] = -np.inf
    return picks


def unobstructed(rows, target, angles):
    """Test the center ray against the actual widths on higher layers."""
    a, e = map(math.radians, angles)
    # Intersect each bead at its middle Z. This refinement catches blockers
    # missed by the coarse projection, including long nearly parallel walls.
    rise = rows[:, 0] - rows[:, 7] * .5 - target[2]
    above = rise > 1e-6
    r = rows[above]
    ray = np.array([math.sin(a), -math.cos(a)]) / math.tan(e)
    relative = target[:2] + rise[above, None] * ray - r[:, 2:4]
    delta = r[:, 4:6] - r[:, 2:4]
    t = np.clip((relative * delta).sum(1) / (delta**2).sum(1), 0, 1)
    return not np.any(((relative - t[:, None] * delta)**2).sum(1) < (.5*r[:, 6])**2)


def scout(rows, bounds, angle=None):
    """Rank a main detail, a different composition and a tighter process study."""
    width = float(np.median(rows[:, 6]))
    extent = max(bounds)
    pitch = max(width * 1.12, extent / 360)
    span = min(extent * .76, np.clip(extent * .50, width * 32, width * 69))
    data = samples(rows, pitch)
    tall = bounds[2] > .24 * max(bounds[:2])
    elevations = (21, 41, 64) if tall else (29, 47, 68)
    views = [angle] if angle else [(a, e) for e in elevations for a in (-27, 56, 146, 235)]
    beauty, study = [], []
    for angles in views:
        projection = project(data[0], pitch, *angles)
        beauty.extend(candidates(rows, data, projection, pitch, span, width, angles, False))
        study.extend(candidates(rows, data, projection, pitch, span * .62, width, angles, True))

    def choose(frames, score):
        ranked = sorted(frames, key=score, reverse=True)
        # Bound refinement cost for large slices. Fall back to the depth buffer
        # if none of the leading candidates has a clear center ray.
        return next((p for p in ranked[:8] if unobstructed(rows, p.center, p.angles)), ranked[0])

    def rating(p):
        return p.score

    primary = choose(beauty, rating)

    def variety(p):
        distance = np.linalg.norm(primary.center - p.center) / span
        elevation = abs(primary.angles[1] - p.angles[1])
        return p.score + .72 * min(distance, 1) + .68 * min(elevation / 35., 1)

    result = {}
    for name, pick in (("detail", primary), ("alternate", choose(beauty, variety)),
                       ("inspect", choose(study, rating))):
        _, (x, y, z), angles, cue, a, field = pick
        result[name] = dict(detail=[float(x), float(y), float(field)], focus=float(z),
                            detail_angle=list(angles), cue=cue, segment=a, slot=int(rows[a, 1])+1,
                            top=float(rows[a, 0]), width=float(rows[a, 6]))
    return result
