"""Read-only Fusion script: print what Fusion's API says about the threads of the open design.

Run it from Fusion's Scripts and Add-Ins window with a design of your own test parts open. It prints
JSON to the Text Commands window. It changes nothing, saves nothing, and shows no dialog.

It settles what docs/fusion-partial-thread.md still lists as open:

- the root and crest of a modeled thread: make rods and holes of M6x1, M10x1.5, and M20x2.5, 40 mm long
- the start end of a partial thread on several faces: thread them modeled, so the helical faces show it
- whether a tapped hole says how deep its thread goes, and whether it is modeled
"""
import json
import math

import adsk.core
import adsk.fusion

MM = 10.0  # Fusion's API measures in cm


def plain(value):
    """A property as something JSON can hold."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    for key in ('value', 'name'):
        try:
            return plain(getattr(value, key))
        except (AttributeError, RuntimeError):
            pass
    return type(value).__name__


def stated(thing, words):
    """Every property of `thing` whose name has one of `words`, or the error it gives."""
    found = {}
    for key in dir(thing):
        if key.startswith('_') or not any(word in key.lower() for word in words):
            continue
        try:
            value = getattr(thing, key)
        except RuntimeError as problem:
            found[key] = f'error: {problem}'
            continue
        if not callable(value):
            found[key] = plain(value)
    return found


def reach(face, origin, axis):
    """How far a face goes along the axis and away from it, in mm, by points on its edges."""
    along, away = [], []
    for edge in face.edges:
        ok, low, high = edge.evaluator.getParameterExtents()
        ok, points = edge.evaluator.getStrokes(low, high, 1e-5) if ok else (False, [])
        for point in points if ok else []:
            apart = origin.vectorTo(point)
            height = apart.dotProduct(axis)
            along.append(height * MM)
            away.append(math.sqrt(max(apart.length ** 2 - height ** 2, 0)) * MM)
    return {'along': [min(along), max(along)], 'radius': [min(away), max(away)]} if along else None


def faces_of(feature):
    """The faces a step made, each measured from the axis of the first cylinder on its body."""
    rows = []
    for face in feature.faces:
        row = {'surface': face.geometry.objectType.split('::')[-1], 'area_mm2': face.area * MM ** 2,
               'reversed': face.isParamReversed}
        round_faces = [face] if row['surface'] == 'Cylinder' else [
            other for other in face.body.faces if other.geometry.objectType.endswith('::Cylinder')]
        if round_faces:
            cylinder = round_faces[0].geometry
            row['axis'] = [cylinder.axis.x, cylinder.axis.y, cylinder.axis.z]
            row['reach_mm'] = reach(face, cylinder.origin, cylinder.axis)
        rows.append(row)
    return rows


def run(_context):
    app = adsk.core.Application.get()
    design = adsk.fusion.Design.cast(app.activeProduct)
    said = {'fusion': app.version, 'threads': [], 'tapped_holes': [], 'bodies': []}
    for component in design.allComponents:
        for thread in component.features.threadFeatures:
            said['threads'].append({
                'step': stated(thread, ('thread', 'model', 'length')),
                'info': stated(thread.threadInfo, ('thread', 'diameter', 'pitch', 'internal', 'hand', 'taper')),
                'faces': faces_of(thread)})
        for hole in component.features.holeFeatures:
            if hole.holeTapType not in (2, 3):  # tapped and taper tapped
                continue
            said['tapped_holes'].append({
                'step': stated(hole, ('thread', 'tap', 'model', 'length')),
                'info': stated(hole.tappedHoleInfo, ('thread', 'diameter', 'pitch', 'internal', 'hand', 'taper')),
                'faces': faces_of(hole)})
        for body in component.bRepBodies:
            mass = body.getPhysicalProperties(adsk.fusion.CalculationAccuracy.VeryHighCalculationAccuracy)
            said['bodies'].append({'volume_mm3': mass.volume * MM ** 3, 'area_mm2': mass.area * MM ** 2,
                                   'faces': body.faces.count})
    app.log(json.dumps(said, indent=1))
