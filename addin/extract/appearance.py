"""How Fusion shows a body: how see-through, and in which color. STEP files from Fusion carry no
transparency, and their color of a solid is that of the body's material even when an appearance on a
component or an occurrence covers it, so both are read from the API. Every read is guarded: what
can't be read counts as opaque, and as no statement about the color.

Fusion's help says that the color comes from the physical material by default, that an appearance
overrides it (Fusion-Model help, "Physical materials and appearances"), and that an occurrence can
have an appearance override of its own (API user manual, "Documents, Products, Components,
Occurrences, and Proxies")."""

from collections import Counter

from .common import items

# A clear plastic or glass material states how it tints light, not how much of it passes.
CLEAR_OPACITY = 0.3
# A see-through panel must still show.
MIN_OPACITY = 0.1
_CLEAR_PROPERTIES = ("transparent_", "solidglass_", "glazing_")
# The properties that hold an appearance's base color, the first one found being the one used.
_COLOR_PROPERTIES = ("generic_diffuse", "opaque_albedo", "metal_f0", "layered_diffuse",
                     "transparent_color", "glazing_transmittance_color",
                     "solidglass_transmittance_color")
# The faces read for each placement of a body before all of them are.
_FACES_READ = 60
# One face in this many may look different and the others still speak for the body.
_ODD_FACES = 10
_PLACEMENTS_READ = 8
_NESTING_READ = 20


def _get(entity, name):
    try:
        return getattr(entity, name, None)
    except Exception:
        return None


def _list(collection):
    try:
        return items(collection)
    except Exception:
        return []


def _as_placed(collection):
    """A list of a collection's entries as they are. `items` gives each one's native object, which
    loses the placement a face or a nested occurrence is seen in."""
    try:
        if collection is None:
            return []
        try:
            return list(collection)
        except TypeError:
            return [collection.item(i) for i in range(collection.count)]
    except Exception:
        return []


def _fraction(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        return None
    return float(value)


def _appearance_opacity(appearance, known):
    """The opacity that the material of `appearance` gives, 1 when it states none."""
    key = _get(appearance, "id") or _get(appearance, "name")
    if key in known:
        return known[key]
    transparency, clear = None, False
    for entry in _list(_get(appearance, "appearanceProperties")):
        identity = str(_get(entry, "id") or "")
        if identity == "generic_transparency":
            transparency = _fraction(_get(entry, "value"))
        elif identity.startswith(_CLEAR_PROPERTIES):
            clear = True
    if transparency:
        opacity = 1.0 - transparency
    else:
        opacity = CLEAR_OPACITY if clear else 1.0
    if key:
        known[key] = opacity
    return opacity


def _rgb(color):
    channels = tuple(_get(color, name) for name in ("red", "green", "blue"))
    if all(type(value) is int and 0 <= value <= 255 for value in channels):
        return channels
    return None


def _property_color(entry):
    """The one color of a color property, else None: a texture without a base color, or several
    colors."""
    several = {_rgb(color) for color in _list(_get(entry, "values"))} - {None}
    if len(several) > 1:
        return None
    return _rgb(_get(entry, "value")) or (several.pop() if several else None)


def _is_color(entry):
    return (str(_get(entry, "objectType") or "").endswith("ColorProperty")
            or _rgb(_get(entry, "value")) is not None)


def _appearance_color(appearance, known):
    """The base color of `appearance` as (red, green, blue), None when it can't be told."""
    key = _get(appearance, "id") or _get(appearance, "name")
    if key in known:
        return known[key]
    entries = _list(_get(appearance, "appearanceProperties"))
    by_id = {str(_get(entry, "id") or ""): entry for entry in entries}
    chosen = next((by_id[name] for name in _COLOR_PROPERTIES if name in by_id), None)
    if chosen is None:
        colored = [entry for entry in entries if _is_color(entry)]
        named = [entry for entry in colored if str(_get(entry, "name")) == "Color"]
        picks = named or colored
        chosen = picks[0] if len(picks) == 1 else None
    color = None if chosen is None else _property_color(chosen)
    if key:
        known[key] = color
    return color


def _look_name(look):
    return None if look is None else str(_get(look, "name"))


def _faces_look(body, known):
    """The appearance that all or nearly all faces of the body have, and True. Else False, with the
    appearance of the faces sampled when those agree, which still says how see-through they are.

    Every face is read once for bodies that look alike in their first faces and as a whole, so
    that placements don't repeat it. `known` caches that."""
    faces = _as_placed(_get(body, "faces"))
    sample = [_get(face, "appearance") for face in faces[:_FACES_READ]]
    names = [_look_name(look) for look in sample]
    key = (_look_name(_get(body, "appearance")), len(faces), tuple(names))
    if len(faces) > _FACES_READ and key in known:
        return known[key]
    need = len(faces) - len(faces) // _ODD_FACES
    counts, looks, most = Counter(), {}, 0
    for index, face in enumerate(faces):
        if most + len(faces) - index < need:
            break  # no appearance can have enough faces any more
        look = sample[index] if index < len(sample) else _get(face, "appearance")
        name = _look_name(look)
        if name is not None:
            looks.setdefault(name, look)
            counts[name] += 1
            most = max(most, counts[name])
    if faces and most >= need:
        result = looks[counts.most_common(1)[0][0]], True
    elif names and None not in names and len(set(names)) == 1:
        result = sample[0], False
    else:
        result = None, False
    known[key] = result
    return result


def _overrides(occurrence):
    """The appearance overrides on a placement and on the ones around it, innermost first."""
    for _ in range(_NESTING_READ):
        if occurrence is None:
            return
        yield _get(occurrence, "appearance")
        occurrence = _get(occurrence, "assemblyContext")


def _shown_color(body, view, occurrence, component, faces, known):
    """The color Fusion shows `view` with: `body` itself, or as the placement `occurrence` has it.

    What all or nearly all faces have comes first, then the body in the context
    of its placement, the placement, the component, the body, and the material. One that only shows
    the material's appearance again doesn't override anything, so the next one is asked."""
    material = _get(_get(body, "material"), "appearance")
    plain = None if material is None else str(_get(material, "name"))

    def candidates():
        look, complete = faces
        if complete:
            yield look
        yield _get(view, "appearance")
        yield from _overrides(occurrence)
        yield _get(component, "appearance")
        yield _get(body, "appearance")

    for look in candidates():
        if look is not None and str(_get(look, "name")) != plain:
            return _appearance_color(look, known)
    return None if material is None else _appearance_color(material, known)


def colored_faces(body):
    """Whether some faces of the body have an appearance of their own. The model has one color for a body."""
    first = None
    for face in _list(_get(body, "faces")):
        name = _look_name(_get(face, "appearance"))
        first = first or name
        if name not in (None, first):
            return True
    return False


def _display_opacity(body, component):
    """The opacity set on the body and its component, apart from the material."""
    design = _get(component, "parentDesign")
    # While a component is active, Fusion fades the others, which says nothing about them.
    if _get(design, "activeOccurrence") is None:
        shown = _fraction(_get(body, "visibleOpacity"))
        if shown is not None:
            return shown
    opacity = 1.0
    for entity in (body, component):
        value = _fraction(_get(entity, "opacity"))
        if value is not None:
            opacity *= value
    return opacity


def _placed(body, component, placements=None):
    """The body as each placement of its component shows it, where an appearance can be overridden,
    each with its placement. `placements` are those of the assembly that is exported. A linked
    component's own design doesn't have them, nor what that assembly overrides there."""
    try:
        if placements:
            occurrences = placements[:_PLACEMENTS_READ]
        else:
            root = component.parentDesign.rootComponent
            occurrences = _as_placed(root.allOccurrencesByComponent(component))[:_PLACEMENTS_READ]
        placed = [(body.createForAssemblyContext(each), each) for each in occurrences]
        return [(view, each) for view, each in placed if view is not None]
    except Exception:
        return []


def body_look(body, component, opacities, colors, placements=None):
    """The opacity from 0 to 1 that Fusion shows `body` with, its color as (red, green, blue) or
    None, and whether placements show different colors. `opacities` and `colors` cache each
    appearance. `placements` are the component's occurrences in the exported assembly.

    A part has one color for all its placements, so the most frequent one wins."""
    known = {}

    def shown(view, occurrence):
        faces = _faces_look(view, known)
        look = faces[0] if faces[0] is not None else _get(view, "appearance")
        value = _appearance_opacity(look, opacities) * _display_opacity(view, component)
        opacity = 1.0 if value > 0.999 else round(max(value, MIN_OPACITY), 3)
        return opacity, _shown_color(body, view, occurrence, component, faces, colors)

    views = [shown(view, occurrence) for view, occurrence in _placed(body, component, placements)]
    alike = {opacity for opacity, _ in views}
    votes = Counter(color for _, color in views if color is not None)
    own = shown(body, None) if len(alike) != 1 or not views else None
    # Placements that differ in opacity can't all be followed, so the part's own look is kept.
    opacity = alike.pop() if len(alike) == 1 else own[0]
    color = votes.most_common(1)[0][0] if votes else (own[1] if not views else None)
    return opacity, color, len(votes) > 1
