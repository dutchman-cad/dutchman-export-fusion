"""Lossless point-frame mapping for Fusion assembly joints (cm/radians to mm/degrees).

Fusion moves `occurrenceOne` along and about the axes of `occurrenceTwo`. SolidCraft moves side
`b` along and about the axes of side `a`. So side `a` is written from `occurrenceTwo`, and every
offset, value and limit keeps its sign.
"""
import math

TYPES = ('rigid', 'revolute', 'slider', 'cylindrical', 'pin_slot', 'planar', 'ball')
# Which of a joint's values are angles; the others are lengths.
ANGLES = dict(revolute=(0,), cylindrical=(0,), pin_slot=(0,), planar=(2,), ball=(0, 1, 2))
LENGTH = 1e-4  # mm
ANGLE = 1e-3   # degrees
MISMATCH = 'joint position does not match where the parts stand'
CUSTOM = 3  # JointDirections.CustomJointDirection
# The member that says which axis of its frame a joint turns or slides along, or stands square to.
AXIS = dict(revolute='rotationAxis', cylindrical='rotationAxis', pin_slot='rotationAxis',
            slider='slideDirection', planar='normalDirection')
# The member that says along which axis of its frame a joint slides across that one.
ACROSS = dict(pin_slot='slideDirection', planar='primarySlideDirection')


def required(value, member):
    result = getattr(value, member, None)
    if result is None:
        raise ValueError(f'joint API member {member} is unavailable')
    return result


def vector(value, scale=1):
    result = [float(required(value, k)) * scale for k in ('x', 'y', 'z')]
    if not all(math.isfinite(v) for v in result):
        raise ValueError('nonfinite joint frame')
    return result


def _cross(a, b):
    return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]


def _param(value, scale):
    if value is None:
        return 0.0
    number = float(getattr(value, 'value', value)) * scale
    if not math.isfinite(number):
        raise ValueError('nonfinite joint origin offset')
    return number


def origin(geometry, occurrence, turn=None):
    """The frame of one joint side. `turn` is the placement that turns its axes, and only its axes:
    Fusion states the origin in the top design's space and the axes in the part's own space.
    """
    # A JointOrigin is its JointGeometry moved by offsets along the geometry's own axes. Flips and
    # angles reorient the frame by a convention that is not read back here: refuse those.
    if hasattr(geometry, 'geometry'):
        angle = _param(getattr(geometry, 'angle', None), 1)
        if abs(angle) > 1e-12 or getattr(geometry, 'isFlipped', False):
            raise ValueError('JointOrigin with a flip or angle is not supported')
        offsets = [_param(getattr(geometry, k, None), 10) for k in ('offsetX', 'offsetY', 'offsetZ')]
        geometry = geometry.geometry
    else:
        offsets = [0.0, 0.0, 0.0]
    point = vector(required(geometry, 'origin'), 10)
    z = vector(required(geometry, 'primaryAxisVector'))
    x = vector(required(geometry, 'secondaryAxisVector'))
    if turn is not None:
        z, x = turned(turn, z), turned(turn, x)
    if any(abs(o) > 0 for o in offsets):
        y = _cross(z, x)
        point = [point[i] + offsets[0]*x[i] + offsets[1]*y[i] + offsets[2]*z[i] for i in range(3)]
    return dict(occurrence=str(required(occurrence, 'name')), point=point, z=z, x=x)


def side_path(joint, member):
    """The names of a joint side's occurrence, from the top of its assembly context down to it."""
    occurrence = getattr(joint, member, None)
    if occurrence is None:
        raise ValueError(f'missing occurrence: the joint has no {member}')
    return occurrence_path(occurrence)


def occurrence_path(occurrence):
    """The names from the top of an occurrence's assembly context down to it."""
    names = []
    while occurrence is not None:
        names.insert(0, str(required(occurrence, 'name')))
        occurrence = getattr(occurrence, 'assemblyContext', None)
    return tuple(names)


def turned(matrix, v):
    """A direction turned by a rigid row-major 3x4 placement."""
    return [sum(matrix[r*4+k] * v[k] for k in range(3)) + 0.0 for r in range(3)]


def place(frame, matrix):
    """A joint frame moved by a rigid row-major 3x4 placement in mm."""
    return dict(frame, point=[p + matrix[r*4+3] for r, p in enumerate(turned(matrix, frame['point']))],
                z=turned(matrix, frame['z']), x=turned(matrix, frame['x']))


def inverse(matrix):
    """The exact inverse of a rigid row-major 3x4 placement."""
    return [matrix[c*4+r] if c < 3 else -sum(matrix[k*4+r] * matrix[k*4+3] for k in range(3)) + 0.0
            for r in range(3) for c in range(4)]


def holds_only(joint, as_built):
    """Whether this is a rigid as-built joint, for which Fusion gives no geometry at all."""
    return (as_built and getattr(joint, 'geometry', None) is None
            and getattr(getattr(joint, 'jointMotion', None), 'jointType', None) == 0)


def standing_frame(matrix, occurrence):
    """The frame of a part itself, from its row-major 3x4 placement in mm. A rigid joint only holds
    two parts where they stand, so any one frame for both sides states it."""
    return dict(occurrence=str(required(occurrence, 'name')), point=[matrix[i] for i in (3, 7, 11)],
                z=[matrix[i] for i in (2, 6, 10)], x=[matrix[i] for i in (0, 4, 8)])


def only_joint_origins(joint, as_built):
    """Whether every frame of the joint comes from a JointOrigin, and none from picked geometry."""
    if holds_only(joint, as_built):
        return False
    members = ('geometry',) if as_built else ('geometryOrOriginOne', 'geometryOrOriginTwo')
    return all(hasattr(required(joint, member), 'geometry') for member in members)


def lies_on(bodies, point):
    """Whether a point in mm, in the bodies' own space, is in or on one of them."""
    try:
        import adsk.core
        import adsk.fusion
        kinds = adsk.fusion.PointContainment
        touching = (kinds.PointInsidePointContainment, kinds.PointOnPointContainment)
        spot = adsk.core.Point3D.create(*(v / 10 for v in point))
        return any(body.pointContainment(spot) in touching for body in bodies)
    except Exception as exc:
        raise ValueError(f'Fusion could not tell whether the joint lies on its part ({exc})') from None


def _dot(a, b):
    return sum(p*q for p, q in zip(a, b))


def seat(row):
    """Check the joint against the placed parts, and write the alignment SolidCraft expects.

    SolidCraft solves a joint again when it opens the design. A joint that states anything other
    than the parts' real placement would move them, so such a joint is refused.
    """
    fixed, moving, kind = row['a'], row['b'], row['type']
    if kind == 'ball':
        return seat_ball(row)
    axis, x = fixed['z'], fixed['x']
    y = _cross(axis, x)
    facing = _dot(axis, moving['z'])
    if abs(abs(facing) - 1) > 1e-7:
        # A rigid joint only holds the parts where they stand, and the axis Fusion reports for a
        # side need not be the one it aligned. With both origins at one point (to 0.001 mm), one
        # frame for both sides states that placement: solving the joint then moves nothing.
        if (kind != 'rigid' or abs(row['offset']) > 1e-9 or abs(row['angle']) > 1e-9
                or math.dist(fixed['point'], moving['point']) > 1e-3):
            raise ValueError('joint axes are not parallel where the parts stand')
        moving.update(point=list(fixed['point']), z=list(axis))
        facing = 1.0
    values = row.get('values') or []
    slide, turn = [0.0]*3, 0.0
    if row.get('values'):
        if kind == 'slider':
            slide[2] = values[0]
        elif kind == 'cylindrical':
            turn, slide[2] = values
        elif kind == 'pin_slot':
            turn, slide[0] = values
        elif kind == 'planar':
            slide[0], slide[1], turn = values
        elif kind == 'revolute':
            turn = values[0]
    slide[2] += row['offset']
    apart = [p - q for p, q in zip(moving['point'], fixed['point'])]
    for along, stated in zip((x, y, axis), slide):
        if abs(_dot(apart, along) - stated) > LENGTH:
            raise ValueError(MISMATCH)
    # SolidCraft's `flip` keeps the two axes pointing the same way; without it they face each other.
    row['flip'] = facing > 0
    # The moving side's X only marks zero for the turn. Fusion can report it unturned, so take it
    # from the turn the joint states.
    angle = math.radians(turn + row['angle'])
    moving['x'] = [math.cos(angle)*p + math.sin(angle)*q + 0.0 for p, q in zip(x, y)]
    return row


def seat_ball(row):
    """A ball joint turns every way about one point, so only that point has to be right. Both sides
    get one frame there, and where the parts stand counts as zero."""
    fixed, moving = row['a'], row['b']
    if any(abs(v) > 1e-9 for v in row.get('values') or []):
        raise ValueError('ball joint away from its rest position: its values have to be set to zero first')
    if abs(row['offset']) > 1e-9:
        raise ValueError("ball joint with an offset: Fusion doesn't say about which of its two points it turns")
    if math.dist(fixed['point'], moving['point']) > LENGTH:
        raise ValueError(MISMATCH)
    moving.update(z=list(fixed['z']), x=list(fixed['x']))
    row.update(flip=True, angle=0.0)
    return row


def free_ball(row, notes):
    """State a ball joint without what SolidCraft counts another way. Its three angles turn about Z,
    Y, and Z again, and Fusion's roll, pitch, and yaw are about three different axes. So a limit on
    one of them would hold back another motion."""
    if any(row['limits']):
        notes.append('exported without its roll, pitch, and yaw limits: SolidCraft counts the angles of a '
                     'ball joint another way, so they would stop other motions')
    if any(abs(v) > 1e-9 for v in row['values']):
        notes.append('it stands turned, and that position counts as zero in the export')
    row['limits'], row['values'] = [None]*3, [0.0]*3


def frame_axes(kind, motion):
    """Which axes of Fusion's joint frame become the Z and the X of the one SolidCraft gets.

    SolidCraft turns about Z, slides along Z, slides a pin along X, and slides a plane along X and Y.
    An axis that isn't X, Y, or Z of the frame is CUSTOM, and then the second one says nothing.
    """
    if kind not in AXIS:
        return 2, 0
    member = AXIS[kind]
    if kind == 'slider':
        axis = getattr(motion, member, None)
        if axis is None:
            raise ValueError('slider slideDirection is unavailable')
        if axis not in (0, 1, 2, CUSTOM):
            raise ValueError('slider slideDirection: custom slide direction coordinate mapping is not supported yet')
    else:
        axis = int(required(motion, member)) if hasattr(motion, member) else 2
        if axis not in (0, 1, 2) and (axis != CUSTOM or kind in ACROSS):
            raise ValueError(f'custom {member} of a {_said(kind)} joint is not supported')
    if kind not in ACROSS:
        return axis, (axis + 1) % 3  # a cyclic change keeps the frame right-handed
    member = ACROSS[kind]
    across = int(required(motion, member)) if hasattr(motion, member) else 0
    if across not in (0, 1, 2):
        raise ValueError(f'custom {member} of a {_said(kind)} joint is not supported')
    if across == axis:
        raise ValueError(f"the {member} of the {_said(kind)} joint is its {AXIS[kind]}, "
                         'and SolidCraft slides such a joint across that axis')
    return axis, across


def _said(kind):
    return kind.replace('_', '-')


def acting(frame, axis, across):
    """A joint frame with these two of its axes as its Z and its X, and a Y that fits them."""
    axes = frame['x'], _cross(frame['z'], frame['x']), frame['z']
    return dict(frame, z=list(axes[axis]), x=list(axes[across]))


def axes_used(joint, as_built=False):
    """Whether the Z and the X of its frames decide how a joint moves. An axis that doesn't only
    marks zero, and then nothing depends on it."""
    motion = joint.jointMotion
    kind = TYPES[int(motion.jointType)]
    if kind in ('rigid', 'ball'):
        return False, False
    if kind == 'planar' and as_built and not any(
            getattr(getattr(motion, member, None), side, True)
            for member in ('primarySlideLimits', 'secondarySlideLimits', 'rotationLimits')
            for side in ('isMinimumValueEnabled', 'isMaximumValueEnabled')):
        return True, False  # it slides freely all over the plane
    member = AXIS[kind]
    return True, kind in ACROSS or getattr(motion, member, 2) != 2


def unit(motion, member, name=''):
    """A direction that the motion of a joint states, with length 1."""
    direction = vector(required(motion, member))
    size = math.hypot(*direction)
    if size < 1e-9:
        raise ValueError(f'{name}{member} has no length')
    return [v/size + 0.0 for v in direction]


def custom_axis(frames, motion):
    """Turn both frames so that the custom slide direction is their Z. Their X is square to it."""
    along_direction(frames, unit(motion, 'slideDirectionVector', 'slider '))


def along_direction(frames, z):
    """Turn both frames so that `z` is their Z. Their X is square to it."""
    fixed = frames[0]
    # The frame axis furthest from the slide direction is never close to parallel with it.
    seed = min((fixed['x'], fixed['z']), key=lambda axis: abs(_dot(axis, z)))
    square = [p - _dot(seed, z)*q for p, q in zip(seed, z)]
    size = math.hypot(*square)
    x = [v/size + 0.0 for v in square]
    for frame in frames:
        # A slider never turns its parts, so one pair of axes for both sides holds them as they
        # stand. For a joint that turns, seat() works out the X of the moving side.
        frame['z'], frame['x'] = list(z), list(x)


def confirm_slide_space(row, matrices):
    """Refuse a custom slide direction unless it must be in the top design's space.

    `matrices` place the two sides' parts in the top design. The direction could have been stated in
    the space of either part. That reading is harmless when it gives the same direction, and it is
    ruled out when it would put the moving part elsewhere: seat() has checked the travel to 1e-4 mm.
    """
    direction, travel = row['a']['z'], (row.get('values') or [0.0])[0]
    for matrix in matrices:
        other = place(row['a'], matrix)['z']
        apart = math.dist(direction, other)
        if apart > 1e-7 and abs(travel)*apart < 1e-3:
            raise ValueError("custom slide direction can't be shown to be in the top design's space")


def limit(value, scale, name='', notes=None):
    """The two bounds, or None. What the model can't state is left out and named in `notes`."""
    notes = [] if notes is None else notes
    unit = 'mm' if scale == 10 else 'degrees'

    def stated(member):
        number = getattr(value, member, None)
        return '' if number is None else f' ({float(number)*scale:.6g} {unit})'
    if getattr(value, 'isRestValueEnabled', False):
        notes.append(f"the rest value{stated('restValue')} of the {name} limits was left out")
    lo, hi = required(value, 'isMinimumValueEnabled'), required(value, 'isMaximumValueEnabled')
    if not lo and not hi:
        return None
    if not lo or not hi:
        side = 'minimum' if lo else 'maximum'
        notes.append(f"exported without {name} limits: only the {side}{stated(side + 'Value')} is set, "
                     'and a joint limit needs both sides')
        return None
    bounds = [float(required(value, 'minimumValue'))*scale, float(required(value, 'maximumValue'))*scale]
    if not all(math.isfinite(v) for v in bounds) or bounds[0] > bounds[1]:
        raise ValueError('invalid joint limits')
    return bounds


def values_after(row, motion):
    """The joint's values once `motion` has moved side `b`, with side `a` held still.

    The values and frames of `row` go together, and `motion` is stated in the same space. The answer
    is exact but for whole turns, or the motion is refused as one this joint can't make.
    """
    kind, fixed = row['type'], row['a']
    values = list(row.get('values') or [])
    z, x = fixed['z'], fixed['x']
    y = _cross(z, x)
    moved = [p - q for p, q in zip(place(row['b'], motion)['point'], row['b']['point'])]
    slid = [_dot(moved, axis) for axis in (x, y, z)]
    new_x = turned(motion, x)
    turn = math.degrees(math.atan2(_dot(new_x, y), _dot(new_x, x)))
    leans = math.dist(turned(motion, z), z) > math.radians(ANGLE)
    if not leans and abs(turn) <= ANGLE and all(abs(v) <= LENGTH for v in slid):
        return values
    if kind == 'ball':  # any turn about its point, and where the parts stand counts as zero
        if any(abs(v) > LENGTH for v in slid):
            raise ValueError(MISMATCH)
        return values
    along = dict(slider=(2,), cylindrical=(2,), planar=(0, 1), pin_slot=(0,)).get(kind, ())
    if (leans or (kind not in ANGLES and abs(turn) > ANGLE)
            or any(abs(v) > LENGTH for i, v in enumerate(slid) if i not in along)):
        raise ValueError(MISMATCH)
    if kind == 'slider':
        return [values[0] + slid[2]]
    if kind == 'planar':
        return [values[0] + slid[0], values[1] + slid[1], values[2] + turn]
    if kind == 'pin_slot':
        return [values[0] + turn, values[1] + slid[0]]
    return [values[0] + turn] + ([values[1] + slid[2]] if kind == 'cylindrical' else [])


def inside_limits(row, values):
    """Values worked out from the parts, which show an angle only up to whole turns: take the turn
    that is inside the joint's limits."""
    found = list(values)
    for channel in ANGLES.get(row['type'], ()):
        bounds, angle = row['limits'][channel], values[channel]
        if bounds is None:
            continue
        first = math.ceil((bounds[0] - ANGLE - angle) / 360)
        last = math.floor((bounds[1] + ANGLE - angle) / 360)
        if first > last:
            raise ValueError("its parts stand outside the joint's limits")
        if first < last:
            raise ValueError("its limits allow more than one turn, and its parts don't show which one it is on")
        found[channel] = angle + 360*first
    return found


def agrees(row, stated):
    """Whether a joint read from Fusion has the values and origins of `row`, whole turns aside."""
    angles = ANGLES.get(row['type'], ())
    for i, (one, two) in enumerate(zip(row.get('values') or [], stated.get('values') or [])):
        if abs(math.remainder(one - two, 360)) > ANGLE if i in angles else abs(one - two) > LENGTH:
            return False
    return all(math.dist(row[side]['point'], stated[side]['point']) <= LENGTH for side in ('a', 'b'))


def extract_joint(joint, as_built=False, top=False, notes=None):
    """A joint of the top design, checked against the placed parts."""
    row = read_joint(joint, as_built, top=top, notes=notes)
    return row and finish(row)


def finish(row):
    """Check a joint's position, and write it the way SolidCraft expects."""
    sideways = row.pop('_sideways', None)
    if not row['as_built']:
        try:
            return seat(row)
        except ValueError as exc:
            if sideways:
                raise ValueError(f"{exc}; the joint sets {', '.join(sideways)}, which the model can't state") from None
            raise
    values = row.pop('values', [])
    motion = row.pop('_motion', None)
    if any(abs(v) > 1e-9 for v in values):
        row['limits'] = rebase(row['type'], motion, row['limits'], values)
    return row


def rebase(kind, motion, limits, values):
    """Limits of an as-built joint counted from where the parts stand, which is its zero.

    The stored placement is the position at the current motion value, and both sides count the same
    way along the same axis, so each bound is moved by minus that value.
    """
    if kind == 'planar' and not any(limits):
        return limits  # it is free all over the plane, so where it counts from changes nothing
    if kind not in ('revolute', 'slider', 'cylindrical'):
        # The frame's X would have to be known at the current turn, and that is not confirmed.
        raise ValueError(f'as-built {kind} joint with nonzero motion is not supported yet')
    axis = 'slideDirection' if kind == 'slider' else 'rotationAxis'
    if getattr(motion, axis, None) is None:
        raise ValueError(f'as-built joint with nonzero motion: its axis direction ({axis}) is not stated')
    moved = []
    for bounds, value in zip(limits, values):
        if bounds is not None:
            lo, hi = bounds[0] - value, bounds[1] - value
            if lo > 1e-9 or hi < -1e-9:
                raise ValueError('as-built joint stands outside its limits')
            bounds = [min(lo, 0.0), max(hi, 0.0)]  # rounding must not put zero outside
        moved.append(bounds)
    return moved


def _limits_name(member):
    return {'primarySlideLimits': 'primary slide', 'secondarySlideLimits': 'secondary slide'}.get(
        member, member.removesuffix('Limits'))


def has_custom_slide(joint):
    motion = getattr(joint, 'jointMotion', None)
    return getattr(motion, 'jointType', None) == 2 and getattr(motion, 'slideDirection', None) == CUSTOM


def read_joint(joint, as_built=False, turn=None, top=False, notes=None):
    """A joint as Fusion states it, not checked yet. See origin() for turn."""
    if getattr(joint, 'isSuppressed', False):
        return None
    motion = required(joint, 'jointMotion')
    kind = int(required(motion, 'jointType'))
    if kind < 0 or kind >= len(TYPES):
        raise ValueError(f'unsupported Fusion joint type {kind}')
    a, b = getattr(joint, 'occurrenceOne', None), getattr(joint, 'occurrenceTwo', None)
    if a is None or b is None:
        raise ValueError(f'{TYPES[kind]} joint root-component endpoint: root-local origin frames are not mapped yet')
    if holds_only(joint, as_built):
        # Side `a` is occurrenceTwo; its part's own frame is stated in the space of the placements.
        placement = getattr(turn, 'placement', None)
        matrix = placement(b) if placement else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
        oa, ob = standing_frame(matrix, a), standing_frame(matrix, b)
    elif as_built:
        frame = required(joint, 'geometry')
        matrix = turn(frame, a, b) if callable(turn) else turn
        oa, ob = origin(frame, a, matrix), origin(frame, b, matrix)
    else:
        oa = origin(required(joint, 'geometryOrOriginOne'), a,
                    turn(required(joint, 'geometryOrOriginOne'), a) if callable(turn) else turn)
        ob = origin(required(joint, 'geometryOrOriginTwo'), b,
                    turn(required(joint, 'geometryOrOriginTwo'), b) if callable(turn) else turn)
    row = dict(name=str(joint.name), type=TYPES[kind], a=ob, b=oa, as_built=as_built)
    limits = []
    values = []
    angular = 180/math.pi
    channels = {
        'rigid': [], 'revolute': [('rotationLimits', angular)],
        'slider': [('slideLimits', 10)],
        'cylindrical': [('rotationLimits', angular), ('slideLimits', 10)],
        'pin_slot': [('rotationLimits', angular), ('slideLimits', 10)],
        'planar': [('primarySlideLimits', 10), ('secondarySlideLimits', 10), ('rotationLimits', angular)],
        'ball': [('rollLimits', angular), ('pitchLimits', angular), ('yawLimits', angular)],
    }
    for attr, scale in channels[row['type']]:
        limits.append(limit(required(motion, attr), scale, _limits_name(attr), notes))
        value = float(required(motion, attr.replace('Limits', 'Value'))) * scale
        if not math.isfinite(value):
            raise ValueError('nonfinite joint position')
        values.append(value)
    if as_built:
        if any(abs(v) > 1e-9 for v in values):
            rebase(row['type'], motion, limits, values)  # validate before mapping the slide axis
        row['_motion'] = motion
    if limits:
        row['limits'] = limits
    if values:
        row['values'] = values
    if not as_built:
        row['flip'] = bool(required(joint, 'isFlipped'))  # checked below, then set by seat()
        for source, target, scale in [('offset', 'offset', 10), ('angle', 'angle', 180/math.pi)]:
            value = float(required(required(joint, source), 'value'))*scale
            if not math.isfinite(value):
                raise ValueError(f'nonfinite {source}')
            row[target] = value
        # Newer joints can also be moved and tilted across their axis.
        sideways = [label for member, label in (('offsetX', 'an offset along X'), ('offsetY', 'an offset along Y'),
                                                ('angleX', 'an angle about X'), ('angleY', 'an angle about Y'))
                    if abs(_param(getattr(joint, member, None), 1)) > 1e-9]
        if sideways:
            row['_sideways'] = sideways
    if kind == 2:
        direction = getattr(motion, 'slideDirection', None)
        if direction is None:
            raise ValueError('slider slideDirection is unavailable')
        if direction == CUSTOM and not top:
            raise ValueError('slider slideDirection: custom slide direction coordinate mapping is not '
                             'supported yet for a joint inside a component')
        if direction not in (0, 1, 2, CUSTOM):
            raise ValueError('slider slideDirection: custom slide direction coordinate mapping is not supported yet')
        if direction != 2:
            # These act in the original joint frame, before the slide-axis change.
            # Passing them through would instead apply them about/along the slide axis.
            if not as_built and (row['flip'] or row['offset'] != 0 or row['angle'] != 0):
                raise ValueError('non-Z slider with flip, origin offset, or angle is not supported yet; slider along X/Y with a joint offset or angle is not supported')
        if direction == CUSTOM:
            custom_axis((ob, oa), motion)
        elif direction != 2:
            for frame in (oa, ob):
                x, z = frame['x'], frame['z']
                y = [z[1]*x[2]-z[2]*x[1], z[2]*x[0]-z[0]*x[2],
                     z[0]*x[1]-z[1]*x[0]]
                # Cyclic permutations preserve handedness and positive travel.
                frame['x'], frame['z'] = (y, x) if direction == 0 else (z, y)
    return row
