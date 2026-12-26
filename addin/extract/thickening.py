"""Thicken steps whose faces or sides Fusion's own values don't settle: a tangent chain, several
picked faces, and a different thickness on each side.

Which faces the step took, and how far it went on each side of them, is read from the body it made.
From an inner point of a face, the new body has to reach exactly as far along the face's normal as the
step's thickness, and no farther. Every face of the source body is probed, so a face that was taken
or left out against expectation refuses the step. That needs a body of its own: in a join, a cut, or
an intersect, the thickened part doesn't stand alone.

SolidCraft thickens a sheet by one distance to one side, or by half of it to each side. Two different
distances are written as a copy of the faces at the lower distance, which is then thickened by both
together. An offset runs along the same normals, so the result is the same shape.
"""

import math

from . import formulas, geometry, units
from .common import component_key, items, param_value, type_name
from .features import (Unsupported, _body_name, _offset_normal, _operation, _same_entity, _tangent_faces, _xyz,
                       inner_point)

# Faces that meet at less than about five degrees may be in Fusion's chain, whose own limit isn't
# known. This only decides which faces are allowed in it; the new body shows which ones are.
_SMOOTH = 0.996
# With no neighbour that meets a face at less than about 30 degrees, a chain has nowhere to go and
# needs no proof. This is far wider than _SMOOTH, so that no face is left out without a word.
_NEAR = 0.866
_INSIDE, _OUTSIDE = 0, 2  # adsk.fusion.PointContainment
_LEAST = 1e-5  # cm; Fusion takes points closer than about this for one


def read(feature, tid, name, suppressed, ctx, thickness):
    """The step with what settle needs, or None when Fusion's values say all there is to it."""
    inputs = items(getattr(feature, "inputFaces", None))
    symmetric = getattr(feature, "isSymmetric", None)
    if symmetric is None or not inputs:
        return None
    second = param_value(getattr(feature, "thicknessTwo", None), 0.0) or 0.0
    chain = bool(getattr(feature, "isChainSelection", False))
    faces = [entity for entity in inputs if type_name(entity) == "BRepFace"]
    # Symmetric: the new body shows whether the one value is the whole thickness or that of each side.
    shown = (symmetric and len(inputs) == 1 and int(feature.operation) == 3 and not suppressed
             and not getattr(ctx, "read_only", False))
    if not second and not shown:
        if not faces:
            return None  # whole surface bodies have no other faces to follow a chain to
        if len(faces) == 1 and len(inputs) == 1 and not (chain and _smooth(faces, _NEAR)):
            return None
    what = ("Thicken with a different thickness on each side" if second else
            "Thicken with Chain Selection on" if chain else
            "Thicken to both sides" if shown else "Thicken of several picked faces")
    if not math.isfinite(second):
        raise Unsupported(f"{what}: its second thickness isn't a number")
    if suppressed:
        raise Unsupported(f"{what}: the step is suppressed, so no body shows what it thickens")
    if getattr(ctx, "read_only", False):
        raise Unsupported(f"{what}: a linked design's timeline isn't rolled, so its new body can't be compared")
    if int(feature.operation) != 3:
        raise Unsupported(f"{what}: it doesn't make a body of its own, so it can't be read which faces it "
                          "thickens and how far")
    if faces and len(faces) != len(inputs):
        raise Unsupported(f"{what}: it takes picked faces together with whole surface bodies")
    body = _one_body(faces or inputs, what)
    if not faces and getattr(body, "isSolid", True):
        raise Unsupported("ThickenFeature inputFaces: whole solid bodies cannot be thickened")
    spans = _spans(thickness, second, bool(symmetric), bool(getattr(body, "isSolid", False)), what)
    try:
        every = items(body.faces)
        picked = [not faces or any(_same_entity(face, other) for other in faces) for face in every]
        allowed = faces + _smooth(faces) if chain else faces
        rows = []
        for face, taken in zip(every, picked):
            may = taken or any(_same_entity(face, other) for other in allowed)
            # Only a face that can be written needs a point that picks it for certain.
            point = inner_point(face) if may else face.pointOnFace
            rows.append((_xyz(point), geometry.normalize(_offset_normal(face, point)), taken, may))
    except (AttributeError, RuntimeError, TypeError, ValueError) as why:
        raise Unsupported(f"{what}: the faces of {body.name} can't be read") from why
    if not any(picked) or faces and sum(picked) != len(faces):
        raise Unsupported(f"{what}: the picked faces can't be found on {body.name}")
    if int(getattr(feature, "thickenType", 0) or 0) != 0 and sum(picked) > 1:
        raise Unsupported("ThickenFeature with rounded corners: only sharp corners can be exported "
                          "where faces of the surface meet")
    copied = tid + "_thicken_surface"
    entry = {"id": tid, "name": name, "kind": "thicken", "suppressed": suppressed,
             "surface_bodies": [copied if faces else str(body.name)], "source_faces": [],
             "remove_source_faces": bool(faces), "thickness_mm": units.cm_to_mm(thickness), "symmetric": False,
             "operation": _operation(feature, ctx, name), "targets": [], "body_name": _body_name(feature)}
    if faces:
        first = next(point for point, _, taken, _ in rows if taken)
        entry["source_faces"] = [{"body": str(body.name), "point": _mm(first), "body_name": copied}]
    entry["_thicken"] = (what, str(body.name), rows, spans)
    return entry


def _mm(point):
    return [units.cm_to_mm(value) for value in point]


def _smooth(faces, cosine=_SMOOTH):
    """The faces joined to these through smooth or almost smooth edges."""
    try:
        return _tangent_faces(faces, cosine)
    except Unsupported as why:
        raise Unsupported("Thicken with Chain Selection on: it can't be read which faces run smoothly into "
                          "the picked ones") from why


def _one_body(picks, what):
    """The one body that all the picks are on."""
    found = {}
    for pick in picks:
        body = pick if type_name(pick) == "BRepBody" else getattr(pick, "body", None)
        if body is None or not getattr(body, "name", None):
            raise Unsupported("ThickenFeature inputFaces: requires named input bodies")
        owner = getattr(body, "parentComponent", None)
        found[str(body.name), None if owner is None else component_key(owner)] = body
    if len(found) != 1:
        raise Unsupported(f"{what}: its faces are on {len(found)} bodies "
                          f"({', '.join(sorted(name for name, _ in found))}), and only one can be exported")
    return next(iter(found.values()))


def _spans(thickness, second, symmetric, solid, what):
    """How far the step may go along and against the normal of a face, in cm. More than one where it
    isn't known which way Fusion means its values; the new body decides."""
    if second:
        if symmetric:
            raise Unsupported(f"{what}: it is set to symmetric too")
        if (thickness > 0) != (second > 0):
            raise Unsupported(f"{what}: one thickness is negative, so both may be on one side")
        ahead, behind = abs(thickness), abs(second)
        if math.isclose(ahead, behind, rel_tol=1e-9):
            both = formulas.only((ahead, behind))
            return [(both, both)]
        if not solid:
            # The outside of a solid is the same everywhere. A sheet that is made again from its steps
            # may look the other way, and then the two distances would be swapped.
            raise Unsupported(f"{what}: its faces are on a surface body, and it isn't known that the front of "
                              "the exported surface is on the same side")
        return [(ahead, behind), (behind, ahead)]
    if symmetric:
        whole = abs(thickness)
        return [(whole / 2, whole / 2), (whole, whole)]
    return [(thickness, 0.0) if thickness > 0 else (0.0, -thickness)]


def _margin(spans):
    """How close to its ends the new body is probed: a hundredth of the thinnest side, and near enough
    to tell the ways apart."""
    margin = min(value for span in spans for value in span if value > 0) / 100
    for one in spans:
        for other in spans:
            apart = [abs(p - q) for p, q in zip(one, other) if p != q]
            margin = min([margin, *(value / 4 for value in apart)])
    return margin


def _taken(body, rows, span, margin):
    """Which faces the body stands on from end to end of `span`, or None when one of them is neither
    taken whole nor left out whole."""
    import adsk.core
    ahead, behind = span

    def at(point, normal, height):
        spot = adsk.core.Point3D.create(*[float(p + height * n) for p, n in zip(point, normal)])
        return int(body.pointContainment(spot))
    found = []
    for index, (point, normal, _, _) in enumerate(rows):
        within = [at(point, normal, height) == _INSIDE for height in (ahead - margin, margin - behind)]
        beyond = [at(point, normal, height) == _OUTSIDE for height in (ahead + margin, -behind - margin)]
        if all(within) and all(beyond):
            found.append(index)
        elif any(within):
            return None
    return found


def settle(feature, entry, state):
    """State the faces and sides that the new body shows, with the marker just after the step."""
    what, source, rows, spans = state
    try:
        made = items(feature.bodies)
    except (AttributeError, RuntimeError, TypeError) as why:
        raise Unsupported(f"{what}: the body it makes can't be read") from why
    if len(made) != 1 or getattr(made[0], "isSolid", None) is not True:
        raise Unsupported(f"{what}: it has to make one solid body to compare, and Fusion gives {len(made)} bodies")
    margin = _margin(spans)
    if margin < _LEAST:
        raise Unsupported(f"{what}: its thicknesses are too small or too much alike to tell apart on the new body")
    picked = {index for index, row in enumerate(rows) if row[2]}
    allowed = {index for index, row in enumerate(rows) if row[3]}
    fits = []
    try:
        for span in spans:
            taken = _taken(made[0], rows, span, margin)
            if taken is not None and picked <= set(taken) <= allowed:
                fits.append((span, taken))
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError) as why:
        raise Unsupported(f"{what}: it can't be read where the new body is") from why
    if len(fits) != 1:
        raise Unsupported(f"{what}: the new body doesn't show " + (
            "which side has which thickness" if fits else
            f"that it stands on the picked faces of {source}, and on whole faces next to them, by the stated thickness"))
    (ahead, behind), taken = fits[0]
    entry["symmetric"] = ahead == behind
    entry["thickness_mm"] = units.cm_to_mm(ahead + behind if ahead else -behind)
    if not entry["source_faces"]:
        return
    points = [_mm(rows[index][0]) for index in sorted(taken, key=lambda index: (index not in picked, index))]
    copied = entry["source_faces"][0]
    copied["point"] = points[0]
    if len(points) > 1:
        copied["other_points"] = points[1:]
    if ahead and behind and ahead != behind:
        copied["distance_mm"] = units.cm_to_mm(-behind)
