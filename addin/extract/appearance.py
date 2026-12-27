"""How Fusion shows a body: how see-through, and in which color. STEP files from Fusion carry no
transparency, and their color of a solid is that of the body's material even when an appearance on a
component or an occurrence covers it, so both are read from the API. Every read is guarded: what
can't be read counts as opaque, and as no statement about the color.

Fusion's help says that the color comes from the physical material by default, that an appearance
overrides it (Fusion-Model help, "Physical materials and appearances"), and that an occurrence can
have an appearance override of its own (API user manual, "Documents, Products, Components,
Occurrences, and Proxies")."""

from collections import Counter

from . import picture_color, units
from .common import items

# The luminance in cd/m2 at which a glow adds as much as a base color of the same value. Measured on
# flat boxes in Fusion 2707, for three pairs of colors and levels from 0 to 3000.
_FULL_GLOW = 300.0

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
# AppearanceSourceTypes of a face whose appearance is set on the face itself: the face's own, or an
# override on it. The other sources are the body, the occurrence, and the material.
_SET_ON_FACE = (3, 4)
# The faces of one body that are listed with a color of their own. A scan can have many more.
MAX_FACE_COLORS = 2000
PICTURES = "_picture_files"  # Separate from appearance keys (tuples); never in a model row.
_PLAIN_GRAY = (176, 176, 176)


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


def _owner(appearance):
    """The design or library that holds the appearance, as text, else None. Never the object itself:
    one that is freed after its document was closed can end Fusion."""
    parent = _get(appearance, "parent")
    document = _get(parent, "parentDocument")
    for entity in (_get(document, "dataFile"), document, parent):
        for name in ("id", "name"):
            value = _get(entity, name)
            if isinstance(value, str) and value:
                return value
    return None


def _look_key(appearance, overridden=False):
    """What tells an appearance from the others of a design. The ID alone doesn't: the appearances
    copied from one of the library's keep its ID and get names of their own.

    With `overridden` it was read where an occurrence overrides the appearance. It can then belong to
    the assembly or to the part's own design, which can both have one with this ID and name, so the
    key names the owner too. There is no key when Fusion doesn't tell the owner."""
    names = _get(appearance, "id"), _get(appearance, "name")
    if not any(names):
        return None
    if not overridden:
        return names
    owner = _owner(appearance)
    return (owner, *names) if owner else None


def _appearance_opacity(appearance, known, overridden=False):
    """The opacity that the material of `appearance` gives, 1 when it states none."""
    key = _look_key(appearance, overridden)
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
    color = _rgb(_get(entry, "value")) or (several.pop() if several else None)
    # Fusion uses black when the picture, rather than this property, supplies the color.
    return None if color == (0, 0, 0) and _has_texture(entry) else color


def _has_texture(entry):
    return (_get(entry, "hasConnectedTexture") is True
            or _get(entry, "connectedTexture") is not None)


def _textured(appearance):
    """Whether a picture gives the color. One that only gives the roughness or a relief doesn't count."""
    return any(_has_texture(entry) and (_is_color(entry) or str(_get(entry, "id")) in _COLOR_PROPERTIES)
               for entry in _list(_get(appearance, "appearanceProperties")))


def _is_color(entry):
    return (str(_get(entry, "objectType") or "").endswith("ColorProperty")
            or _rgb(_get(entry, "value")) is not None)


def _linear(channel):
    """The amount of light of a color channel from 0 to 255."""
    value = channel / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _channel(light):
    value = 12.92 * light if light <= 0.0031308 else 1.055 * min(light, 1.0) ** (1 / 2.4) - 0.055
    return round(255 * value)


def _with_glow(color, by_id):
    """`color` with the light that the appearance gives off by itself, like a lit display. SolidCraft
    has no such setting for a body, so without this a white display would be as dark as its base."""
    if color is None or _get(by_id.get("opaque_emission"), "value") is not True:
        return color
    level = _get(by_id.get("opaque_luminance"), "value")
    glow = by_id.get("opaque_luminance_modifier")
    glow = None if glow is None else _property_color(glow)
    if type(level) not in (int, float) or not 0 < level < float("inf") or glow is None:
        return color
    return tuple(_channel(_linear(base) + _linear(light) * level / _FULL_GLOW)
                 for base, light in zip(color, glow))


def _chosen(appearance):
    """The base property and all properties, without following texture objects."""
    entries = _list(_get(appearance, "appearanceProperties"))
    by_id = {str(_get(entry, "id") or ""): entry for entry in entries}
    chosen = next((by_id[name] for name in _COLOR_PROPERTIES if name in by_id), None)
    if chosen is None:
        colored = [entry for entry in entries if _is_color(entry)]
        named = [entry for entry in colored if str(_get(entry, "name")) == "Color"]
        picks = named or colored
        chosen = picks[0] if len(picks) == 1 else None
    return chosen, by_id


def _picture_color(entry, pictures):
    if not _has_texture(entry):
        return None
    properties = _list(_get(_get(entry, "connectedTexture"), "properties"))
    by_id = {str(_get(prop, "id") or ""): prop for prop in properties}
    path = _get(by_id.get("unifiedbitmap_Bitmap"), "value")
    if not isinstance(path, str) or not path:
        return None
    if path not in pictures:
        pictures[path] = picture_color.average_color(path)
    color = pictures[path]
    if color is None:
        return None
    if _get(by_id.get("unifiedbitmap_Invert"), "value") is True:
        color = tuple(255 - channel for channel in color)
    amount = _get(by_id.get("unifiedbitmap_RGBAmount"), "value")
    if type(amount) in (int, float) and 0 <= amount < float("inf"):
        color = tuple(round(min(255, channel * amount)) for channel in color)
    if _get(by_id.get("common_Tint_toggle"), "value") is True:
        tint = _rgb(_get(by_id.get("common_Tint_color"), "value"))
        if tint is not None:
            color = tuple(round(base * channel / 255) for base, channel in zip(color, tint))
    return color


def gives_light(appearance):
    """Whether the appearance is set to give off light. Reads no picture."""
    return any(str(_get(entry, "id") or "") == "opaque_emission" and _get(entry, "value") is True
               for entry in _list(_get(appearance, "appearanceProperties")))


def _base_and_shown(appearance, pictures=None):
    """The base color of `appearance` as (red, green, blue), and the one it shows with the light that
    it gives off. Both are None when they can't be told."""
    chosen, by_id = _chosen(appearance)
    base = _picture_color(chosen, pictures if pictures is not None else {})
    if base is None:
        base = None if chosen is None else _property_color(chosen)
    return base, _with_glow(base, by_id)


def _appearance_color(appearance, known, overridden=False):
    """The color that `appearance` shows as (red, green, blue), None when it can't be told."""
    key = _look_key(appearance, overridden)
    if key in known:
        return known[key]
    pictures = known.setdefault(PICTURES, {})
    color = _base_and_shown(appearance, pictures)[1]
    if key:
        known[key] = color
    return color


def _look_name(look):
    return None if look is None else str(_get(look, "name"))


def _faces_look(body, known, scope=()):
    """The appearance that all or nearly all faces of the body have, and True. Else False, with the
    appearance of the faces sampled when those agree, which still says how see-through they are.

    Every face is read once for bodies that look alike in their first faces and as a whole, so
    that placements don't repeat it. `known` caches that for one body. `scope` tells the overrides
    of its placement from others with the same names."""
    faces = _as_placed(_get(body, "faces"))
    sample = [_get(face, "appearance") for face in faces[:_FACES_READ]]
    names = [_look_name(look) for look in sample]
    key = (scope, _look_name(_get(body, "appearance")), len(faces), tuple(names))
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


def _overrides_key(overrides, colors):
    """Plain values that are the same only for placements with the same overrides."""
    return tuple(None if look is None else
                 _look_key(look, True) or (_look_key(look), _appearance_color(look, colors, True))
                 for look in overrides)


def _shown_color(body, view, overrides, component, faces, known, fallback=False):
    """The color Fusion shows `view` with: `body` itself, or as a placement with `overrides` has it.

    What all or nearly all faces have comes first, then the body in the context
    of its placement, the placement, the component, the body, and the material. One that only shows
    the material's appearance again doesn't override anything, so the next one is asked. An
    override can have the name of the material's appearance and still be another one, as it can
    belong to another design. Its color tells."""
    material = _get(_get(body, "material"), "appearance")
    plain = None if material is None else str(_get(material, "name"))
    overridden = any(look is not None for look in overrides)

    def candidates():
        look, complete = faces
        if complete:
            yield look, overridden
        yield _get(view, "appearance"), overridden
        for look in overrides:
            yield look, True
        yield _get(component, "appearance"), False
        yield _get(body, "appearance"), False

    def own():
        return None if material is None else _appearance_color(material, known)

    for look, placed in candidates():
        if look is None:
            continue
        if str(_get(look, "name")) != plain:
            color = _appearance_color(look, known, placed)
            if color is not None or not fallback or not _textured(look):
                return color
        if placed and _appearance_color(look, known, True) not in (None, own()):
            return _appearance_color(look, known, True)
    return own()


def colored_faces(body):
    """Whether some faces of the body have another appearance than others, which is all that can be
    said when Fusion doesn't tell where a face's appearance comes from."""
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
        occurrences = placements or _as_placed(component.parentDesign.rootComponent.allOccurrencesByComponent(component))
        placed = [(body.createForAssemblyContext(each), each) for each in _telling(occurrences)]
        return [(view, each) for view, each in placed if view is not None]
    except Exception:
        return []


def _override_names(occurrence):
    return tuple(_look_key(look, True) or _look_key(look) for look in _overrides(occurrence) if look is not None)


def _telling(occurrences):
    """The first placements, and of all others one for each further set of overrides that they have:
    a copy without overrides of its own looks like the first ones."""
    first, seen = list(occurrences[:_PLACEMENTS_READ]), set()
    if len(occurrences) <= _PLACEMENTS_READ:
        return first
    seen.update(map(_override_names, first))
    for each in occurrences[_PLACEMENTS_READ:]:
        names = _override_names(each)
        if names not in seen:
            seen.add(names)
            first.append(each)
    return first


def _copies_like(occurrences, placed):
    """How many of all placements have the overrides of each one in `placed`."""
    if len(occurrences or ()) <= _PLACEMENTS_READ:
        return [1] * len(placed)
    every = Counter(map(_override_names, occurrences))
    names = [_override_names(each) for each in placed]
    return [every[name] / names.count(name) for name in names]


def _shown_opacity(view, look, component, opacities, overridden=False):
    value = _appearance_opacity(look, opacities, overridden) * _display_opacity(view, component)
    return 1.0 if value > 0.999 else round(max(value, MIN_OPACITY), 3)


def _display_view(body, views, component):
    """The placement to read the opacity of the whole body from, which holds for its faces too.
    Placements that differ in it can't all be followed, so then it is the body itself."""
    display = {_display_opacity(view, component) for view, _ in views}
    return views[0][0] if len(display) == 1 else body


def _look_of_every_face(body):
    """The appearance that is set on every face of the body, when it is one and the same, else
    None. Fusion shows the whole body in it, whatever the body has underneath."""
    first = None
    for face in _as_placed(_get(body, "faces")):
        if _get(face, "appearanceSourceType") not in _SET_ON_FACE:
            return None
        look = _get(face, "appearance")
        if look is None or (first is not None and _look_name(look) != _look_name(first)):
            return None
        first = look
    return first


def _face_point(face):
    """A point in mm that the face's own evaluator puts on the face, else None."""
    try:
        point = face.pointOnFace
        evaluator = face.evaluator
        found, at = evaluator.getParameterAtPoint(point)
        if found is True and evaluator.isParameterOnFace(at) is True:
            return units.point3_mm(point)
    except Exception:
        pass
    return None


def face_looks(body, component, color, opacity, opacities, colors, placements=None):
    """The faces of `body` that look other than the body, which Fusion shows with `color` and
    `opacity`: a list with one entry for each look, with a point on each of its faces.

    Only an appearance that is set on a face counts. A face without one shows what the body has
    underneath, and is listed only when nearly all other faces gave the body their own color.

    Returns the list, how many faces lose their color for each reason, how many were over the
    limit, and whether Fusion left unsaid for some face where its appearance comes from."""
    faces = _as_placed(_get(body, "faces"))
    own, others, unsaid = [], [], False
    for face in faces:
        source = _get(face, "appearanceSourceType")
        if not isinstance(source, int):
            unsaid = True
        elif source in _SET_ON_FACE:
            own.append(face)
        else:
            others.append(face)
    lost, looks = Counter(), {}
    if not own:
        return [], lost, 0, unsaid
    # A body whose faces all look alike needs no face colors, but can still lose a picture.
    if not colored_faces(body):
        look = _get(own[0], "appearance")
        if _appearance_color(look, colors) is None and _textured(look):
            lost["their color comes from a texture; its picture isn't exported"] += len(own)
        return [], lost, 0, unsaid
    stated = (None if color is None else tuple(color)), opacity
    plain = _look_name(_get(body, "appearance"))
    views = _placed(body, component, placements)
    seen = _display_view(body, views, component)
    alike = 0
    for face in own:
        look = _get(face, "appearance")
        shown = None if look is None else _appearance_color(look, colors)
        if shown is None:
            if look is not None and _look_name(look) != plain:
                reason = ("their color comes from a texture; its picture isn't exported" if _textured(look)
                          else "their color can't be told")
                lost[reason] += 1
            continue
        key = shown, _shown_opacity(seen, look, component, opacities)
        if key == stated:
            alike += 1
        else:
            looks.setdefault(key, []).append(face)
    if others and alike >= len(faces) - len(faces) // _ODD_FACES:
        view, occurrence = views[0] if views else (body, None)
        overrides = list(_overrides(occurrence))
        shown = _shown_color(body, view, overrides, component, (None, False), colors, fallback=True)
        key = shown, _shown_opacity(view, _get(view, "appearance"), component, opacities,
                                    any(look is not None for look in overrides))
        if shown is None:
            lost["their color can't be told"] += len(others)
        elif key != stated:
            looks.setdefault(key, []).extend(others)
    entries, listed, over = [], 0, 0
    # The looks with the fewest faces come first, so that the limit drops as few looks as it can.
    for (shown, see), group in sorted(looks.items(), key=lambda item: len(item[1])):
        points = []
        for face in group:
            if listed >= MAX_FACE_COLORS:
                over += 1
                continue
            point = _face_point(face)
            if point is None:
                lost["no point could be checked to lie on the face"] += 1
                continue
            points.append(point)
            listed += 1
        if points:
            entry = {"color": list(shown), "points_mm": points}
            if see < 1:
                entry["opacity"] = see
            entries.append(entry)
    return entries, lost, over, unsaid


def body_look(body, component, opacities, colors, placements=None):
    """The opacity from 0 to 1 that Fusion shows `body` with, its color as (red, green, blue) or
    None, and whether placements show different colors. `opacities` and `colors` cache each
    appearance, and serve only bodies of one design. `placements` are the component's occurrences in
    the exported assembly.

    A part has one color for all its placements, so the most frequent one wins."""
    known = {}

    def shown(view, occurrence, fallback=False):
        overrides = list(_overrides(occurrence))
        overridden = any(look is not None for look in overrides)
        faces = _faces_look(view, known, _overrides_key(overrides, colors) if overridden else ())
        look = faces[0] if faces[0] is not None else _get(view, "appearance")
        opacity = _shown_opacity(view, look, component, opacities, overridden)
        return opacity, _shown_color(body, view, overrides, component, faces, colors, fallback)

    every = _look_of_every_face(body)
    if every is not None:
        # An appearance on a face wins over those of the placements, so they all look alike.
        seen = _display_view(body, _placed(body, component, placements), component)
        color = _appearance_color(every, colors)
        if color is not None or not _textured(every):
            return _shown_opacity(seen, every, component, opacities), color, False

    placed = _placed(body, component, placements)
    views = [shown(view, occurrence) for view, occurrence in placed]
    alike = {opacity for opacity, _ in views}
    votes = Counter()
    copies_like = _copies_like(placements, [occurrence for _, occurrence in placed])
    for (_, color), copies in zip(views, copies_like):
        if color is not None:
            votes[color] += copies
    # A known placement color wins over copies whose only color comes from a fallback.
    if not votes:
        for (view, occurrence), copies in zip(placed, copies_like):
            color = shown(view, occurrence, fallback=True)[1]
            if color is not None:
                votes[color] += copies
    own = shown(body, None, fallback=True) if len(alike) != 1 or not views else None
    # Placements that differ in opacity can't all be followed, so the part's own look is kept.
    opacity = alike.pop() if len(alike) == 1 else own[0]
    color = votes.most_common(1)[0][0] if votes else (own[1] if not views else None)
    if color is None and body_texture_note(body, component, placements, colors=colors):
        color = _PLAIN_GRAY
    return opacity, color, len(votes) > 1


def _looks_of(body, component, placements):
    """Every appearance that `body` can show, each one once.

    The faces are read on the body itself and not again on each placement: a placement shows a face
    with that same appearance, or with one that it gives the whole body. Fusion makes a new object for
    each face of each placement, and a design has thousands of placements."""
    found, seen = [], set()

    def add(look, overridden=False):
        if look is None:
            return
        key = _look_key(look, overridden)
        if key is not None:
            if key in seen:
                return
            seen.add(key)
        found.append(look)

    add(_get(component, "appearance"))
    add(_get(_get(body, "material"), "appearance"))
    add(_get(body, "appearance"))
    for face in _as_placed(_get(body, "faces")):
        add(_get(face, "appearance"))
    for view, occurrence in _placed(body, component, placements):
        overrides = list(_overrides(occurrence))
        add(_get(view, "appearance"), any(look is not None for look in overrides))
        for look in overrides:
            add(look, True)
    return found


def body_texture_note(body, component, placements=None, colors=None, color=None, include_gray=True):
    """Explain a picture average or a gray fallback, without identifying the file."""
    if (colors is not None and color is not None and color != _PLAIN_GRAY
            and not any(value is not None for value in colors.get(PICTURES, {}).values())):
        return None
    looks = _looks_of(body, component, placements)
    textured = [look for look in looks if _textured(look)]
    if colors is not None and color is not None:
        for look in textured:
            chosen, by_id = _chosen(look)
            average = _picture_color(chosen, colors.setdefault(PICTURES, {}))
            if average is not None and _with_glow(average, by_id) == color:
                return (f"Info: {_get(body, 'name') or 'body'}: the picture isn't exported; "
                        "the body has its average color")
    if include_gray and textured and (color is None or (color == _PLAIN_GRAY and colors is not None
                    and all(_appearance_color(look, colors) is None for look in looks))):
        return (f"Info: {_get(body, 'name') or 'body'}: the picture can't be read; "
                "the body has plain gray (176, 176, 176)")
    return None
