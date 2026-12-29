"""Find walls in a floor plan: two parallel lines, a wall's thickness apart, are its faces."""

import numpy as np
import shapely
from shapely.geometry import Polygon

# In metres.
THINNEST, THICKEST = 0.05, 0.4
NOTCH = 0.2
SAME_LINE = 0.001
PARALLEL = np.radians(0.1)


def find_walls(segments, metres_per_unit):
    """Return (wall polygons, number of lines left without a partner) for [[x, y], [x, y]] pairs."""
    segments = np.asarray(segments, dtype=float)
    origin = segments.min(axis=(0, 1))  # survey coordinates would cost precision
    segments = (segments - origin) * metres_per_unit
    run = segments[:, 1] - segments[:, 0]
    keep = np.hypot(*run.T) > SAME_LINE
    segments, run = segments[keep], run[keep]
    angles = np.arctan2(run[:, 1], run[:, 0]) % np.pi
    angles[angles > np.pi - PARALLEL / 2] -= np.pi

    walls, unpaired = [], 0
    for group in _clusters(angles, PARALLEL):
        angle = np.median(angles[group])
        along = np.array([np.cos(angle), np.sin(angle)])
        across = np.array([-along[1], along[0]])
        lines = _join(segments[group] @ along, (segments[group] @ across).mean(axis=1))
        quads, alone = _pair(lines)
        unpaired += alone
        walls += [Polygon(np.outer(q[:, 0], along) + np.outer(q[:, 1], across)) for q in quads]
    # Growing and shrinking fills the notches left where walls of different thickness meet.
    merged = shapely.union_all(walls).buffer(NOTCH / 2, join_style="mitre")
    merged = shapely.set_precision(merged.buffer(-NOTCH / 2, join_style="mitre"), 1e-4)
    solids = [p for p in getattr(merged, "geoms", [merged]) if not p.is_empty]
    return [
        shapely.transform(p, lambda points: points / metres_per_unit + origin) for p in solids
    ], unpaired


def _clusters(values, tolerance):
    """Yield index arrays of values that lie within tolerance of the smallest in their cluster."""
    order = np.argsort(values)
    ordered = values[order]
    start = 0
    while start < len(order):
        stop = np.searchsorted(ordered, ordered[start] + tolerance, side="right")
        yield order[start:stop]
        start = stop


def _join(spans, offsets):
    """Join pieces of one line into (offset, start, end) rows, sorted by offset.

    A break no wider than a wall is where another wall meets this one, so it is bridged. Doors and
    windows are wider and stay open.
    """
    lines = []
    for group in _clusters(offsets, SAME_LINE):
        offset = offsets[group].mean()
        pieces = sorted(np.sort(spans[group], axis=1).tolist())
        start, end = pieces[0]
        for a, b in pieces[1:]:
            if a > end + THICKEST:
                lines.append((offset, start, end))
                start, end = a, b
            end = max(end, b)
        lines.append((offset, start, end))
    return np.array(lines)


def _pair(lines):
    """Match lines nearest first, using each stretch once. Return (quads, unmatched line count)."""
    offsets, starts, ends = lines.T
    candidates = []
    for i, offset in enumerate(offsets):
        near = np.searchsorted(offsets, offset + THINNEST - 1e-6)
        far = np.searchsorted(offsets, offset + THICKEST + 1e-6)
        shared = np.minimum(ends[near:far], ends[i]) - np.maximum(starts[near:far], starts[i])
        for j in near + np.flatnonzero(shared > SAME_LINE):
            candidates.append((offsets[j] - offset, i, int(j)))

    free = [[(start, end)] for _, start, end in lines.tolist()]
    quads, used = [], set()
    for gap, i, j in sorted(candidates):
        shared = [(max(a, c), min(b, d)) for a, b in free[i] for c, d in free[j]]
        for start, end in shared:
            if end - start < gap / 2:
                continue  # a sliver
            # Where one face runs on a little further, the wall turns a corner: mitre it.
            faces = []
            for k in (i, j):
                a, b = next((a, b) for a, b in free[k] if a <= start and end <= b)
                left = a if start - a <= THICKEST else start
                right = b if b - end <= THICKEST else end
                faces.append((left, right))
                free[k].remove((a, b))
                free[k] += [(a, left), (right, b)]
            (a, b), (c, d) = faces
            low, high = offsets[i], offsets[j]
            quads.append(np.array([(a, low), (b, low), (d, high), (c, high)]))
            used |= {i, j}
    return quads, len(lines) - len(used)
