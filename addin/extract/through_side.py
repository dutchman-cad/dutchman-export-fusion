"""Which way a through-all goes when Fusion's definition doesn't say it.

A through-all with material on both sides of its start plane can go ahead (along the normal of its
sketch), back, or both ways. Two proofs from the finished step have to agree:

- Its side faces. They all lie ahead of the start plane, or all behind it, or on both sides. On both
  sides they only count when a face crosses the plane, or when two of them lie on one surface.
- Points inside the profile, ahead of the plane and behind it, that were in the bodies just before the
  step. A cut leaves none of them in a body where it went, and all of them where it didn't. An intersect
  does the opposite.

The same two proofs show where a cut starts whose second side goes the same way as its through-all.
"""

from . import geometry, units
from .common import component_key, items
from .extrude_ends import _INSIDE, _LEVEL, _MARGIN, _OUTSIDE, _STEP, SAME_WAY, _frame
from .features import Unsupported, _profile_frame, _profile_samples

OPEN_SIDE = "a through-all cut with material on both sides and no stated side, and "
_SAMPLES = 8  # points of each profile that are looked at
_LEVELS = 8  # parts into which the way to the last body is divided, to look between them


def _homes(feature, ctx):
    """The component whose part is written, and the one that its bodies came from, if there is one."""
    starts = getattr(ctx, "starts", None)
    own = getattr(starts, "component", None) or feature.parentComponent
    return [home for home in (own, getattr(starts, "above", None)) if home is not None]


def _bodies(feature, ctx):
    return [body for home in _homes(feature, ctx) for body in items(home.bRepBodies)]


def _bases(profiles, start_offset):
    """Points inside the profiles on the plane where the extrude starts, in cm, and its normal."""
    # The start offset and both ways are counted along the first profile's normal.
    normal = _frame(profiles[0])[1]
    bases = []
    for profile in profiles:
        origin, x, y, _own = (units.vector3(v) for v in _profile_frame(profile))
        points = list(_profile_samples(profile))
        for point in points[::max(1, len(points) // _SAMPLES)][:_SAMPLES]:
            bases.append([o + point.x * a + point.y * b + start_offset / units.CM_TO_MM * n
                          for o, a, b, n in zip(origin, x, y, normal)])
    return bases, normal


def _codes(bodies, point):
    import adsk.core
    spot = adsk.core.Point3D.create(*point)
    return [int(body.pointContainment(spot)) for body in bodies]


def _levels(low, high, tapered):
    """Heights in mm within a stretch: just inside both of its ends, and some between them. The walls of
    a tapered extrude leave the profile, so only the end nearer to the start plane counts there."""
    edge = _STEP * units.CM_TO_MM
    if high - low <= 2 * edge:
        return []
    inner = [low + edge, high - edge]
    if tapered:
        return [min(inner, key=abs)]
    return inner + [low + (high - low) * n / _LEVELS for n in range(1, _LEVELS)]


def before(feature, ctx, profiles, start_offset, worked, zones, tapered, lead):
    """What `settle` and `settle_start` need, read with the marker just before the extrude.

    `worked` are the bodies it works on. `zones` are named stretches of heights in mm above the start
    plane. For each one, the points that are inside of those bodies, and of no other body, are kept."""
    try:
        bases, normal = _bases(profiles, start_offset)
        names = {str(body.name) for body in worked}
        others = [body for body in _bodies(feature, ctx) if str(body.name) not in names]
        spots = {}
        for zone, (low, high) in zones.items():
            points = [[b + level / units.CM_TO_MM * n for b, n in zip(base, normal)]
                      for level in _levels(low, high, tapered) for base in bases]
            spots[zone] = [point for point in points if _INSIDE in _codes(worked, point)
                           and all(code == _OUTSIDE for code in _codes(others, point))]
        return {"frame": _frame(profiles[0]), "start": start_offset, "spots": spots, "walls": _surfaces(
            face for body in worked for face in items(getattr(body, "faces", None)))}
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(lead + "the material at its profile can't be read") from None


def _surfaces(faces):
    """What each face lies on, without those that can't be read."""
    from .face_moves import _face
    found = []
    for face in faces:
        try:
            found.append(_face(face))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass  # it only can't show that a new wall goes on from it
    return found


def _own_walls(spans, walls):
    """The side faces that the step made alone. One that goes on from a wall the body had before is one
    face with it, so its height says nothing about the step. Without any other, all of them count."""
    from .face_moves import _same_surface
    own = []
    for face, low, high in spans:
        surface = _surfaces([face])
        if not (surface and any(_same_surface(surface[0], wall) for wall in walls)):
            own.append((face, low, high))
    return own or spans


def _left(feature, ctx, proof, lead):
    """{zone: whether its points are still in a body: True, False, or None when there are none}."""
    found = {}
    try:
        bodies = _bodies(feature, ctx)
        if not bodies:
            raise Unsupported(lead + "no body is left that shows where it went")
        for zone, points in proof["spots"].items():
            seen = set()
            for point in points:
                codes = _codes(bodies, point)
                if _INSIDE in codes:
                    seen.add(True)
                elif all(code == _OUTSIDE for code in codes):
                    seen.add(False)
            if len(seen) == 2:
                raise Unsupported(lead + "on one side only a part of the material inside its profile is gone")
            found[zone] = seen.pop() if seen else None
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(lead + "the bodies that it leaves can't be read") from None
    return found


def _spans(feature, ctx, proof, lead):
    """[(side face of this part, lowest, highest)], in mm above the start plane."""
    origin, normal = proof["frame"]
    try:
        homes = {component_key(home) for home in _homes(feature, ctx)}
        spans = []
        for face in items(feature.sideFaces):
            if component_key(face.body.parentComponent) not in homes:
                continue  # a step that several parts share has faces in each of them
            points = [face.pointOnFace, *(vertex.geometry for vertex in items(getattr(face, "vertices", None))),
                      *(edge.pointOnEdge for edge in items(getattr(face, "edges", None)))]
            heights = [geometry.dot([a - b for a, b in zip(units.point3_mm(point), origin)], normal)
                       - proof["start"] for point in points]
            spans.append((face, min(heights), max(heights)))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(lead + "the side faces that it leaves can't be read") from None
    if not spans:
        raise Unsupported(lead + "it leaves no side faces that show where it went")
    return spans


def _ways_of_faces(spans, lead):
    """The ways (1 ahead, -1 back) that the side faces show."""
    from .face_moves import _face, _same_surface
    ahead = [face for face, _low, high in spans if high > _LEVEL]
    behind = [face for face, low, _high in spans if low < -_LEVEL]
    if not (ahead and behind):
        ways = {1} if ahead else {-1} if behind else set()
        if not ways:
            raise Unsupported(lead + "its side faces have no height")
        return ways
    if any(low < -_LEVEL and high > _LEVEL for _face_, low, high in spans):
        return {1, -1}
    try:
        up, down = [_face(face) for face in ahead], [_face(face) for face in behind]
        if any(_same_surface(a, b) for a in up for b in down):
            return {1, -1}
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass  # surfaces that can't be compared don't show that they belong together
    raise Unsupported(lead + "its side faces ahead of the sketch and behind it don't belong together")


def _named(ways):
    return "both ways" if len(ways) == 2 else "ahead" if 1 in ways else "back"


def settle(feature, entry, proof, ctx):
    """Give a through-all without a stated side the way that both proofs show, or refuse it. For an
    intersect that they don't settle, the stated way stays, as the comparison with Fusion's body decides."""
    cut = entry["operation"] == "cut"
    try:
        ways = _ways_of_faces(_spans(feature, ctx, proof, OPEN_SIDE), OPEN_SIDE)
        left = _left(feature, ctx, proof, OPEN_SIDE)
        went = {way for way, stays in left.items() if stays is not None and stays != cut}
        if not went:
            raise Unsupported(OPEN_SIDE + "no point inside its profile shows which way it went")
        if went != ways:
            raise Unsupported(OPEN_SIDE + f"its side faces show {_named(ways)}, but the points inside its "
                              f"profile show {_named(went)}")
    except Unsupported:
        if cut:
            raise
        return
    if not cut:
        if len(ways) == 2 and entry["taper_deg"]:
            raise Unsupported("extrude with a taper: SolidCraft takes none on the second side of an "
                              "intersect that goes through all both ways")
        entry["extent"] = {**entry["extent"], "direction": "symmetric" if len(ways) == 2 else
                           "positive" if 1 in ways else "negative"}
        return
    ahead, behind = (far + _MARGIN for far in proof["reach"])
    if len(ways) == 2:
        entry.update(extent=geometry.extrude_extent("two_sides", ahead, behind), taper2_deg=entry["taper_deg"])
    else:
        entry["extent"] = geometry.extrude_extent("one_side", ahead if 1 in ways else -behind)


def settle_start(feature, entry, proof, ctx):
    """Refuse a cut whose two sides go the same way, unless it starts exactly where its second side ends
    and goes through all from there. It can also go the other way from there, across its sketch."""
    lead, way, near = SAME_WAY + ", and ", proof["way"], proof["near"]
    spans = _own_walls(_spans(feature, ctx, proof, lead), proof["walls"])
    lows = [min(way * low, way * high) for _face, low, high in spans]
    highs = [max(way * low, way * high) for _face, low, high in spans]
    if (abs(max(highs) - near) <= _LEVEL and min(lows) < -_LEVEL
            and not (entry["taper_deg"] or entry.get("taper2_deg"))):
        left = _left(feature, ctx, proof, lead)
        if left["cut"] is not False and False in (left["between"], left["other"]) and \
                True not in (left["between"], left["other"]):
            far = proof["back"] + _MARGIN
            entry.update(extent=geometry.extrude_extent("two_sides", *((near, far) if way == 1 else (far, near))),
                         start_offset_mm=proof["start"], taper2_deg=entry["taper_deg"])
            return
    if abs(min(lows) - near) > _LEVEL:
        raise Unsupported(lead + "its side faces don't start where the other side ends")
    left = _left(feature, ctx, proof, lead)
    if left["cut"] is not False or False in (left["between"], left["other"]):
        raise Unsupported(lead + "the points inside its profile don't show that it starts where the other "
                          "side ends")
