"""What the finished shape says about a mirror of faces, or of bodies together with features.

SolidCraft mirrors features or bodies, and one kind in a step. A mirror of all the faces of earlier
features is written as a mirror of those features when each face has its image after the step. A
mirror of bodies and features is written in the order that the finished bodies show. Everything
"before" is read with the timeline marker just before the step, and the rest just after it.

Lengths are in cm, like Fusion's API.
"""

from types import SimpleNamespace

from . import features, geometry, units
from .bodies import _properties
from .common import items, type_name
from .features import Unsupported

_BOTH = "mirror of bodies and features"
_VOLUME = 1e-6  # relative


def image(plane):
    """The rows of the 3 x 4 matrix that mirrors across a row's plane."""
    normal = plane["normal"]
    twice = 2 * geometry.dot(normal, [v / units.CM_TO_MM for v in plane["origin"]])
    return [[(i == j) - 2 * normal[i] * normal[j] for j in range(3)] + [twice * normal[i]] for i in range(3)]


# ---- faces

def note_faces(feature, ctx):
    """What settle_faces compares: the picked faces, and all faces of the part."""
    if getattr(ctx, "read_only", False):
        raise Unsupported("mirror of faces: a linked design's timeline isn't rolled, so the mirrored "
                          "faces can't be told from the others")
    seed, before = features._seed_faces(feature), features._part_faces(feature)
    if not seed or before is None:
        raise Unsupported("mirror of faces: Fusion doesn't give the shapes of the faces before the step")
    return seed, before


def settle_faces(feature, entry, state, ctx=None):
    """Refuse a mirror of faces unless the part has gained exactly the image of each picked face.

    An image that meets other faces of the part is cut short. A trial leaves that to the rebuilt shape."""
    seed, before = state
    after = features._part_faces(feature)
    if after is None:
        raise Unsupported("mirror of faces: Fusion doesn't give the faces of the part after the step")
    places = [features._pattern_shift([0, 0, 0]), image(entry["plane"])]
    new = features._new_faces(after, before)
    if features._copies_missing(seed, new, places, True) != []:
        reason = ("mirror of faces: the part didn't gain the image of every picked face, so a mirror of "
                  "the features that made them could give another shape" + features._face_numbers(seed, places, new))
        if not new or not features._tries(ctx, entry["name"], reason):
            raise Unsupported(reason)


# ---- bodies and features

def _measures(body):
    properties = _properties(body)
    return float(properties.volume), units.vector3(properties.centerOfMass)


def _read(feature):
    """Each body of the feature's component by its name: its faces, volume, and center of mass."""
    try:
        found = [(str(body.name), SimpleNamespace(faces=features._pattern_faces(body.faces), measures=_measures(body)))
                 for body in items(feature.parentComponent.bRepBodies)]
    except (AttributeError, RuntimeError, TypeError):
        return None
    return dict(found) if len({name for name, _ in found}) == len(found) else None


def _operations(sources):
    """The operations of the mirrored features: 0 for a join and 1 for a cut, or None for a step
    whose repetition in the same place can change something."""
    found = set()
    for source in sources:
        try:
            operation = 1 if type_name(source) == "HoleFeature" else getattr(source, "operation", None)
        except RuntimeError:
            operation = None
        found.add(int(operation) if operation in (0, 1) else None)
    return found


def note_bodies(feature, sources, combine, cut):
    """What settle_bodies compares. `cut` names the bodies on both sides of the mirror plane."""
    return SimpleNamespace(before=_read(feature), operations=_operations(sources), combine=combine, cut=cut)


def _same_faces(found, expected):
    left = list(found)
    for face in expected:
        at = features._face_at(left, *face)
        if at is None:
            return False
        del left[at]
    return not left


def _imaged(faces, rows):
    return [(kind, area, features._moved(rows, center)) for kind, area, center in faces]


def settle_bodies(feature, entry, state):
    """Which mirrors give the shape that Fusion shows: "bodies" for the bodies first, "features" for
    the features first, or "joined" when a mirror of the bodies, joined to their originals, is all
    there is. For the first two, the copies are named in the row when they are told apart."""
    after, sources, rows = _read(feature), entry["bodies"], image(entry["plane"])
    lead = _BOTH + (" with copies joined to their originals" if state.combine else "")
    if state.combine:
        gained = 0 if after is None or state.before is None else len(after) - len(state.before)
        if gained != len(sources):
            _check_joined(lead, state, after, sources, rows)
            return "joined"
        # Copies that were to be joined, but don't touch their originals, are bodies of their own.
        if not state.cut:
            return "bodies"
    where = f"{lead}: the mirror plane cuts through the bounds of {', '.join(state.cut)}"
    if state.before is None or after is None or any(name not in state.before or name not in after for name in sources):
        raise Unsupported(where + ", and Fusion doesn't give the faces that show which is mirrored first")
    new = [name for name in after if name not in state.before]
    if None in state.operations:
        raise Unsupported(where + ", and a mirrored feature neither joins nor cuts, so mirroring it a second "
                          "time in one place could change something")

    def paired(shapes):
        """The copy of each source, when every copy is the image of the source in `shapes`."""
        names = []
        for source in sources:
            expected = _imaged(shapes[source].faces, rows)
            hits = [name for name in new if expected and _same_faces(after[name].faces, expected)]
            if len(hits) != 1 or hits[0] in names:
                return None
            names += hits
        return names if len(names) == len(new) else None
    # Features first: each copy is the image of its body with the mirrored features in it.
    names = paired(after)
    if names:
        entry["body_names"] = names
        return "features"
    names = paired(state.before)
    if names is None:
        raise Unsupported(where + ", and the new bodies are neither the images of the bodies as they were nor "
                          "as they are after the step, so it isn't known which is mirrored first")
    if state.operations != {1}:
        # The copy lies partly in its original, and SolidCraft could join the two there.
        raise Unsupported(where + ", and the bodies are mirrored first, so a mirrored join would touch both a "
                          "body and its copy")
    entry["body_names"] = names
    return "bodies"


def _check_joined(lead, state, after, sources, rows):
    """Refuse joined copies unless every body is just itself and its image: the mirrored features
    then change nothing, whichever is mirrored first.

    Cuts can only take away from a body and its image, and joins can only add to them, so with one
    kind of them the volume tells.
    """
    if state.cut:
        raise Unsupported(f"{lead}: the mirror plane cuts through the bounds of {', '.join(state.cut)}, so a joined "
                          "copy lies in its original, and the volume can't tell which is mirrored first")
    if state.operations not in ({0}, {1}):
        raise Unsupported(f"{lead}: the features don't all join or all cut, so the volume can't show that "
                          "mirroring them too changes nothing")
    if state.before is None or after is None or set(after) != set(state.before):
        raise Unsupported(f"{lead}: the bodies before and after the step can't be read or matched by name, so it "
                          "isn't known that each copy was joined to its own original")
    for name, body in after.items():
        old = state.before[name]
        if name not in sources:
            if not _same_faces(body.faces, old.faces):
                raise Unsupported(f"{lead}: it also changes body {name}, which isn't mirrored, so it isn't known "
                                  "which is mirrored first")
            continue
        (volume, center), (single, middle) = body.measures, old.measures
        halfway = [(a + b) / 2 for a, b in zip(middle, features._moved(rows, middle))]
        if not single > 0 or abs(volume - 2 * single) > _VOLUME * volume or not geometry.close(center, halfway, 1e-4):
            raise Unsupported(f"{lead}: body {name} is not just itself and its image after the step, so the "
                              "result can depend on which is mirrored first")
