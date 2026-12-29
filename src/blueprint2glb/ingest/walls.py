"""Find walls in a floor plan: two parallel lines, a wall's thickness apart, are its faces.

So are two concentric arcs. A polygon is a wall already.
"""

import numpy as np
import shapely
from shapely.geometry import Polygon

# In metres.
THINNEST, THICKEST = 0.05, 0.4
NOTCH = 0.2
SAME_LINE = 0.001
PARALLEL = np.radians(0.1)
ARC_ERROR = 0.001


def find_walls(items, metres_per_unit):
    """Return (wall polygons, number of lines left without a partner).

    An item is a line [start, end], an arc [start, end, center] that runs anticlockwise, or a
    polygon, with (x, y) points.
    """
    solids = [item for item in items if isinstance(item, Polygon)]
    lines = [item for item in items if not isinstance(item, Polygon)]
    points = [p for line in lines for p in line] + [p.bounds[:2] for p in solids]
    origin = np.min(points, axis=0)  # survey coordinates would cost precision
    walls = [shapely.transform(p, lambda xy: (xy - origin) * metres_per_unit) for p in solids]
    unpaired = 0
    for size, find in ((2, _straight_walls), (3, _curved_walls)):
        same = [line for line in lines if len(line) == size]
        if same:
            found, alone = find((np.array(same, dtype=float) - origin) * metres_per_unit)
            walls += found
            unpaired += alone
    # Growing and shrinking fills the notches left where walls of different thickness meet.
    merged = shapely.union_all(walls).buffer(NOTCH / 2, join_style="mitre")
    merged = shapely.set_precision(merged.buffer(-NOTCH / 2, join_style="mitre"), 1e-4)
    solids = [p for p in getattr(merged, "geoms", [merged]) if not p.is_empty]
    return [
        shapely.transform(p, lambda points: points / metres_per_unit + origin) for p in solids
    ], unpaired


def _straight_walls(segments):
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
    return walls, unpaired


def _curved_walls(arcs):
    """Pair arcs like lines: the radius is the offset, the way round the centre the span."""
    walls, unpaired = [], 0
    centers = arcs[:, 2]
    for column in _clusters(centers[:, 0], SAME_LINE):
        for row in _clusters(centers[column, 1], SAME_LINE):
            group = arcs[column[row]]
            center = group[:, 2].mean(axis=0)
            spokes = group[:, :2] - group[:, 2:]
            radii = np.hypot(*spokes[:, 0].T)
            angles = np.arctan2(spokes[..., 1], spokes[..., 0]) % (2 * np.pi)
            reach = radii.max()  # turns angles into lengths
            spans, offsets = [], []
            for (start, end), radius in zip(angles, radii, strict=True):
                # Cut at angle 0, where it starts again.
                pieces = [(start, end)] if start < end else [(start, 2 * np.pi), (0, end)]
                kept = [(a * reach, b * reach) for a, b in pieces if (b - a) * radius > SAME_LINE]
                spans += kept
                offsets += [radius] * len(kept)
            if not spans:
                continue
            quads, alone = _pair(_join(np.array(spans), np.array(offsets)))
            unpaired += alone
            for (a, low), (b, _), (d, high), (c, _) in quads:
                rings = [_arc(low, a / reach, b / reach), _arc(high, d / reach, c / reach)]
                walls.append(Polygon(np.concatenate(rings) + center))
    return walls, unpaired


def _arc(radius, start, end):
    step = 2 * np.arccos(1 - min(ARC_ERROR / radius, 1))
    angles = np.linspace(start, end, int(np.ceil(abs(end - start) / step)) + 1)
    return radius * np.column_stack([np.cos(angles), np.sin(angles)])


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
