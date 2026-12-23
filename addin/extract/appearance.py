"""How see-through Fusion shows a body. STEP files from Fusion carry no transparency, so it is read
from the API. Every read is guarded: what can't be read counts as opaque."""

from .common import items

# A clear plastic or glass material states how it tints light, not how much of it passes.
CLEAR_OPACITY = 0.3
# A see-through panel must still show.
MIN_OPACITY = 0.1
_CLEAR_PROPERTIES = ("transparent_", "solidglass_", "glazing_")
_FACES_READ = 60
_PLACEMENTS_READ = 8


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


def _shown_appearance(body):
    """The appearance on the body's faces when they agree, because that is what Fusion draws, and
    the body's own otherwise."""
    looks = [_get(face, "appearance") for face in _list(_get(body, "faces"))[:_FACES_READ]]
    if looks and all(look is not None for look in looks):
        if len({str(_get(look, "name")) for look in looks}) == 1:
            return looks[0]
    return _get(body, "appearance")


def colored_faces(body):
    """Whether some faces of the body have an appearance of their own. The model has one color for a body."""
    names = {str(_get(look, "name")) for face in _list(_get(body, "faces"))[:_FACES_READ]
             for look in [_get(face, "appearance")] if look is not None}
    return len(names) > 1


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


def _placed(body, component):
    """The body as each placement of its component shows it, where an appearance can be overridden."""
    try:
        root = component.parentDesign.rootComponent
        occurrences = _list(root.allOccurrencesByComponent(component))[:_PLACEMENTS_READ]
        return [body.createForAssemblyContext(occurrence) for occurrence in occurrences]
    except Exception:
        return []


def body_opacity(body, component, known):
    """The opacity from 0 to 1 that Fusion shows `body` with. `known` caches each appearance."""
    def shown(entity):
        value = (_appearance_opacity(_shown_appearance(entity), known)
                 * _display_opacity(entity, component))
        return 1.0 if value > 0.999 else round(max(value, MIN_OPACITY), 3)

    placed = {shown(proxy) for proxy in _placed(body, component) if proxy is not None}
    # Placements that differ can't all be followed by one part, so the part's own look is kept.
    return placed.pop() if len(placed) == 1 else shown(body)
