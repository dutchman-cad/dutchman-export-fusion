"""Exact straight boundaries when a region has lost a sketch entity reference."""

import math

from . import relations, units
from .common import type_name


def straight_piece(piece, rows):
    """The sole exported line covering a straight piece, or None. Never infer a curved boundary
    from a few points, nor choose between overlapping lines or construction geometry."""
    geometry = piece.geometry
    if type_name(geometry) != "Line3D":
        return None
    ends = [geometry.startPoint, geometry.endPoint]
    if any(not all(math.isfinite(v) for v in (p.x, p.y, p.z)) or abs(p.z) > 1e-8 for p in ends):
        return None
    ends = [units.point2_mm(p) for p in ends]
    near = relations.SAME_MM
    if math.dist(*ends) <= near:
        return None
    found = []
    for eid, (kind, row) in rows.items():
        if kind != "lines":
            continue
        a, b = row["start"], row["end"]
        length = math.dist(a, b)
        if not math.isfinite(length) or length <= near:
            continue
        ux, uy = ((q - p) / length for p, q in zip(a, b))
        if all(abs((x - a[0]) * uy - (y - a[1]) * ux) <= near
               and -near <= (x - a[0]) * ux + (y - a[1]) * uy <= length + near
               for x, y in ends):
            found.append(eid)
    return found[0] if len(found) == 1 else None
