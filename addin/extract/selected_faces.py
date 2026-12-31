"""Native rectangular and circular face patterns, only in a checked trial."""

import copy
import itertools
import math

from . import features, units
from .common import component_key, native, type_name


def read(feature, tid, name, suppressed, ctx):
    """Read the entire alternative before any maker check moves the timeline.

    Keep only plain values, including the selected seed and the component's faces.
    An unreadable selection leaves every existing reading and refusal alone.
    """
    if suppressed or not getattr(ctx, 'trying', False) or getattr(ctx, 'read_only', False):
        return None
    try:
        faces = [native(face) for face in features.selected_pattern_faces(feature)]
        if not faces:
            return None
        body = faces[0].body
        component = feature.parentComponent
        if (not body.name or component_key(body.parentComponent) != component_key(component)
                or any(not features._same_entity(body, face.body) for face in faces)):
            return None
        picks = []
        for face in faces:
            # Unlike inner_point's usual use, this selection must be measured:
            # its fallback to an unchecked point could pick an adjoining face.
            point = features.inner_point(face, measured=True)
            point = units.point3_mm(point)
            if not all(math.isfinite(v) for v in point):
                return None
            picks.append({'body': str(body.name), 'point': point})
        reader = {'RectangularPatternFeature': features._read_rectangular_pattern,
                  'CircularPatternFeature': features._read_circular_pattern}.get(type_name(feature))
        if reader is None:
            return None
        quiet = copy.copy(ctx)
        quiet.warnings = list(getattr(ctx, 'warnings', []))
        entry = reader(feature, tid, name, False, quiet, face_picks=picks)
        try:
            seed = features._pattern_faces(faces)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            seed = None
        entry['_pattern'].update(trial_faces=True, needs_proof=True, seed=seed,
                                 faces_before=features._part_faces(feature))
        return entry
    except (features.Unsupported, AttributeError, RuntimeError, TypeError, ValueError, OverflowError):
        return None


def extract(reader, feature, tid, name, suppressed, ctx, seeds):
    """Keep the older reading first, or use the saved face reading after its refusal."""
    saved = (getattr(ctx, 'face_pattern_entry', None) if getattr(ctx, 'face_pattern_read', False)
             else read(feature, tid, name, suppressed, ctx))
    if suppressed or getattr(ctx, 'read_only', False) or not getattr(ctx, 'trying', False):
        saved = None
    if saved is not None:
        saved = _copy(saved)
        saved.update(id=tid, name=name)
        saved['parameters']['name'] = name
    if saved is not None and getattr(ctx, 'face_pattern_only', False):
        return saved
    try:
        entry = reader(feature, tid, name, suppressed, ctx, seeds)
    except features.Unsupported as why:
        if saved is None or not features._tries(ctx, name, str(why)):
            raise
        return saved
    if saved is not None:
        entry['_pattern']['face_way'] = saved
        entry['_pattern']['face_ctx'] = ctx
    return entry


def _copy(value):
    """Copy plain rows without copying the context that a count check uses."""
    if isinstance(value, dict):
        return {key: _copy(part) for key, part in value.items()}
    if isinstance(value, list):
        return [_copy(part) for part in value]
    if isinstance(value, tuple):
        return tuple(_copy(part) for part in value)
    return value


def _rows(entry, owns):
    base = {k: v for k, v in entry.items() if not k.startswith('_') and k != 'other_ways'}
    return [{**base, 'id': entry['id'] + ('_opposite' if i else ''),
             'name': own.get('name', entry['name']), 'parameters': own} for i, own in enumerate(owns)]


def _candidates(entry, check):
    """The existing direction and symmetry candidates, with possible missing copies.

    When Fusion cannot prove which copies are suppressed, try their possible places.
    Bound the alternatives as other trial readings do; the final bodies decide.
    """
    from . import pattern_skips
    choices = []
    for own, places in check.get('candidates', []):
        owns = [{**entry['parameters'], **own}] if check.get('turns') else own
        skips = check.get('skips', 0)
        if check.get('turns'):
            copies = [(0, i + 1) for i in range(1, len(places))]
        else:
            copies = [(half, i) for half, params in enumerate(owns)
                      for i in range(2, len(pattern_skips.instances(params)) + 1)]
        for missing in itertools.islice(itertools.combinations(copies, skips), 32):
            params = copy.deepcopy(owns)
            for half, number in missing:
                params[half].setdefault('skip', []).append(number)
            rows = _rows(entry, params)
            if rows not in choices:
                choices.append(rows)
            if len(choices) >= 32:
                return choices
    return choices


def _native(feature, entry, check, settle):
    choices = _candidates(entry, check)
    try:
        others = settle(feature, entry, check)
    except features.Unsupported:
        if not choices:
            raise  # An unreadable axis or distance still needs API evidence.
        first, *others = choices.pop(0)
        entry.clear()
        entry.update(first)
    own = _rows(entry, [entry['parameters']]) + others
    choices = [rows for rows in choices if rows != own]
    if not others:
        entry.setdefault('other_ways', []).extend({'if_shape_differs': True, 'steps': rows} for rows in choices)
    return others


def settle(feature, entry, check, settle):
    """Missing instance proof in a face trial is left to the finished-body comparison."""
    if check.get('trial_faces'):
        return _native(feature, entry, check, settle)
    saved = check.get('face_way')
    try:
        others = settle(feature, entry, check)
    except features.Unsupported as why:
        if saved is None or not features._tries(check['face_ctx'], entry['name'], str(why)):
            raise
        entry.clear()
        entry.update(saved)
        native_check = entry.pop('_pattern')
        return _native(feature, entry, native_check, settle)
    if saved is not None:
        if others:
            # Each half is a timeline row of its own. Replacing the first with
            # both halves would leave the old second half in the timeline too.
            for row in (entry, *others):
                native = _rows(row, [{k: v for k, v in row['parameters'].items()
                                     if k not in ('features', 'bodies', 'join')}])[0]
                native['parameters']['faces'] = saved['parameters']['faces']
                native['parameters']['body'] = saved['parameters']['body']
                row.setdefault('other_ways', []).append({'if_shape_differs': True, 'steps': [native]})
            return others
        native_check = saved.pop('_pattern')
        try:
            more = _native(feature, saved, native_check, settle)
        except features.Unsupported:
            return others
        ways = saved.pop('other_ways', [])
        entry.setdefault('other_ways', []).extend([
            {'if_shape_differs': True, 'steps': [saved, *more]}, *ways])
    return others
