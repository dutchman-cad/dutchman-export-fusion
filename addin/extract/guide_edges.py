"""Model edges used as guides, captured by the same exact reader as sweep paths."""

from types import SimpleNamespace

from . import geometry
from .common import native
from .features import Reads, Unsupported, _move_plane, _reference, _required
from .sweep_path import Path, sub, world
from .wire import extract_wires, frame


def capture(raw, feature, tid, name, suppressed, ctx):
    """One edge as one flat sketch, in the feature's component. No context is registered here:
    the caller only keeps the sketch if all of the step's other checks pass."""
    try:
        relative = _reference(raw, feature, ctx, "guide edge", suppressed)
        edge = Reads(native(raw))
        # Name failed geometry reads too, including the curve's settings. The wire reader refuses
        # nonplanar, periodic, or otherwise unrepresentable curves without approximating them.
        geometry = Reads(_required(edge, "geometry"))
        wire = extract_wires([SimpleNamespace(edges=[SimpleNamespace(geometry=geometry)])],
                             tid, name, suppressed, SimpleNamespace())
        row, = wire["sketches"]
        row["suppressed"] = suppressed
        if relative:
            row["plane"] = _move_plane(row["plane"], relative)
        return row
    except (AttributeError, RuntimeError, TypeError, ValueError) as why:
        raise Unsupported(f"guide edge: {why}") from why


def capture_chain(raw, feature, tid, name, suppressed, ctx):
    """Put a coplanar chain in the one sketch that a loft guide requires. Every control point,
    and both axes of every arc, must fit the plane; no curve is fitted or sampled into a sketch."""
    rows = [capture(edge, feature, f"{tid}_{i}", name, suppressed, ctx) for i, edge in enumerate(raw, 1)]
    if len(rows) == 1:
        row, = rows
        return row, [curve["id"] for kind in ("lines", "arcs", "splines") for curve in row.get(kind, [])]
    curves, points = [], []
    for sketch in rows:
        plane = sketch["plane"]
        for kind in ("lines", "arcs", "splines"):
            for curve in sketch.get(kind, []):
                curves.append((plane, kind, curve))
                if kind == "splines":
                    points.extend(world(plane, point) for point in curve["points"])
                else:
                    points.extend(world(plane, curve[key]) for key in ("start", "end"))
                if kind == "arcs":
                    center = world(plane, curve["center"])
                    points += [center, *[[c + curve["radius_mm"] * v for c, v in zip(center, plane[key])]
                                         for key in ("x_dir", "y_dir")]]
    plane = frame(points)  # the wire reader's existing coplanarity check and tolerance

    def placed(old, point):
        away = sub(world(old, point), plane["origin"])
        return [geometry.dot(away, plane[key]) for key in ("x_dir", "y_dir")]

    row = dict(kind="sketch", id=tid, name=f"{name} guide", suppressed=suppressed,
               plane=plane, lines=[], arcs=[], splines=[], circles=[], points=[])
    refs = []
    normal = geometry.cross(plane["x_dir"], plane["y_dir"])
    for old, kind, curve in curves:
        # Control-point splines are named s1, s2, ... by the sketch command itself.
        eid = f"s{len(row['splines']) + 1}" if kind == "splines" else f"g{len(refs) + 1}"
        fresh = dict(curve, id=eid)
        for key in ("start", "end", "center"):
            if key in curve:
                fresh[key] = placed(old, curve[key])
        if kind == "splines":
            fresh["points"] = [placed(old, point) for point in curve["points"]]
        if kind == "arcs" and geometry.dot(normal, geometry.cross(old["x_dir"], old["y_dir"])) < 0:
            fresh["sweep_deg"] = -curve["sweep_deg"]
        row[kind].append(fresh)
        refs.append(dict(sketch=tid, curve=fresh["id"]))
    Path(refs, {tid: row})  # refuse disconnected curves instead of making an unrelated guide
    return row, [ref["curve"] for ref in refs]
