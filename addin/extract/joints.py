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
OUTSIDE = "its parts stand outside the joint's limits"
AS_BUILT_OUTSIDE = 'as-built joint stands outside its limits'
CUSTOM = 3  # JointDirections.CustomJointDirection
# The member that says which axis of its frame a joint turns or slides along, or stands square to.
AXIS = dict(revolute='rotationAxis', cylindrical='rotationAxis', pin_slot='rotationAxis',
            slider='slideDirection', planar='normalDirection')
# The member that says along which axis of its frame a joint slides across that one.
ACROSS = dict(pin_slot='slideDirection', planar='primarySlideDirection')


def required(value, member):
    try:
        result = getattr(value, member, None)
    except RuntimeError as exc:  # Fusion can fail on a single value of a joint that it shows and moves
        raise ValueError(f"Fusion doesn't give the joint's {member} ({exc})") from None
    if result is None:
        raise ValueError(f'Fusion does not give the joint setting {member}; check the joint in Fusion and export again')
    return result


def vector(value, scale=1):
    result = [float(required(value, k)) * scale for k in ('x', 'y', 'z')]
    if not all(math.isfinite(v) for v in result):
        raise ValueError('the joint position or axis has infinite or undefined coordinates')
    return result


def _cross(a, b):
    return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]


def _param(value, scale):
    if value is None:
        return 0.0
    number = float(getattr(value, 'value', value)) * scale
    if not math.isfinite(number):
        raise ValueError('the joint origin offset is infinite or undefined')
    return number


def _sideways(joint):
    """The offsets and tilts across its axis that the joint sets, and those that Fusion can't give.
    Only the wording of a note depends on them."""
    stated, unread = [], []
    for member, label in (('offsetX', 'an offset along X'), ('offsetY', 'an offset along Y'),
                          ('angleX', 'an angle about X'), ('angleY', 'an angle about Y')):
        try:
            if abs(_param(getattr(joint, member, None), 1)) > 1e-9:
                stated.append(label)
        except RuntimeError:
            unread.append(member)
    return stated, unread


def origin(geometry, occurrence, turn=None):
    """The frame of one joint side. `turn` is the placement that turns its axes, and only its axes:
    Fusion states the origin in the top design's space and the axes in the part's own space.
    """
    # A JointOrigin is its JointGeometry moved by offsets along the geometry's own axes. A flip
    # reverses its Z and an angle turns it about Z. See changed_origin() for what that leaves open.
    flipped = False
    if hasattr(geometry, 'geometry'):
        change = changed_origin(geometry)
        flipped = change == 'flip'
        offsets = [_param(getattr(geometry, k, None), 10) for k in ('offsetX', 'offsetY', 'offsetZ')]
        if change and any(abs(o) > 0 for o in offsets):
            raise ValueError(f"joint origin with a {change} and an offset is not supported: Fusion doesn't say "
                             'whether the offset counts before or after it')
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
    if flipped:
        z = [-v + 0.0 for v in z]
    return dict(occurrence=str(required(occurrence, 'name')), point=point, z=z, x=x)


def changed_origin(geometry):
    """'flip' or 'angle' for a JointOrigin whose X axis isn't the one of its geometry, else None."""
    if not hasattr(geometry, 'geometry'):
        return None
    if getattr(geometry, 'isFlipped', False):
        return 'flip'
    return 'angle' if abs(_param(getattr(geometry, 'angle', None), 1)) > 1e-12 else None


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
    slide = [slide[0] + row.get('offset_x', 0.0), slide[1] + row.get('offset_y', 0.0), slide[2] + row['offset']]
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
    moving.update(point=list(fixed['point']), z=list(fixed['z']), x=list(fixed['x']))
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
            raise ValueError('slider joint: Fusion does not give its slide direction')
        if axis not in (0, 1, 2, CUSTOM):
            raise ValueError('slider joint: the custom slide direction cannot be placed in the design with certainty')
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
        if row['limits'][channel] is not None:
            found[channel] = _turn_inside(row['limits'][channel], values[channel])
    return found


def _turn_inside(bounds, angle):
    first = math.ceil((bounds[0] - ANGLE - angle) / 360)
    last = math.floor((bounds[1] + ANGLE - angle) / 360)
    if first > last:
        raise ValueError(OUTSIDE)
    if first < last:
        raise ValueError("its limits allow more than one turn, and its parts don't show which one it is on")
    return angle + 360*first


def keep_inside(row):
    """Refuse a joint whose value is past its own limits. SolidCraft moves such a value to the limit,
    and the part with it. An angle may be a whole turn away, which is the same position."""
    values, limits = row.get('values') or [], list(row.get('limits') or [])
    angles = ANGLES.get(row['type'], ())
    for channel, (value, bounds) in enumerate(zip(values, limits)):
        if bounds is None:
            continue
        slack = ANGLE if channel in angles else LENGTH
        if not bounds[0] - slack <= value <= bounds[1] + slack:
            if channel not in angles:
                raise ValueError(OUTSIDE)
            value = _turn_inside(bounds, value)
            row['values'] = values = values[:channel] + [value] + values[channel+1:]
        # Rounding must not put the part past a limit either.
        limits[channel] = [min(bounds[0], value), max(bounds[1], value)]
    if limits:
        row['limits'] = limits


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
    stated, unread = row.pop('_sideways', ((), ()))
    locked = row.pop('_locked', False)
    if not row['as_built']:
        try:
            row = seat(row)
        except ValueError as exc:
            said = [str(exc)]
            if stated:
                said.append(f"the joint sets {', '.join(stated)}, which the model can't state")
            if unread:
                said.append(f"Fusion doesn't give its {', '.join(unread)}")
            raise ValueError('; '.join(said)) from None
        keep_inside(row)
        if locked:
            row['limits'] = [[value, value] for value in row['values']]
        return row
    if row.pop('_held', False):
        row['b'] = dict(row['a'], occurrence=row['b']['occurrence'])
    values = row.pop('values', [])
    motion = row.pop('_motion', None)
    if any(abs(v) > 1e-9 for v in values):
        row['limits'] = rebase(row['type'], motion, row['limits'], values)
    elif any(bounds and not bounds[0] - 1e-9 <= 0 <= bounds[1] + 1e-9 for bounds in row.get('limits') or []):
        raise ValueError(AS_BUILT_OUTSIDE)
    if locked:
        row['limits'] = [[0.0, 0.0] for _ in values]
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
                raise ValueError(AS_BUILT_OUTSIDE)
            bounds = [min(lo, 0.0), max(hi, 0.0)]  # rounding must not put zero outside
        moved.append(bounds)
    return moved


def _limits_name(member):
    return {'primarySlideLimits': 'primary slide', 'secondarySlideLimits': 'secondary slide'}.get(
        member, member.removesuffix('Limits'))


def has_custom_slide(joint):
    motion = getattr(joint, 'jointMotion', None)
    return getattr(motion, 'jointType', None) == 2 and getattr(motion, 'slideDirection', None) == CUSTOM


HEALTHY, FAILED, ROLLED_BACK = 0, 2, 4  # FeatureHealthStates


def health(joint):
    """Fusion's health state of a joint, or None when it doesn't give one."""
    for holder in (lambda: joint.timelineObject, lambda: joint):
        try:
            return int(holder().healthState)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            continue
    return None


def refuse_broken(joint):
    """Refuse a joint that holds nothing in Fusion as the design stands."""
    state = health(joint)
    if state == ROLLED_BACK:
        raise ValueError('it is rolled back past the timeline position slider, so it holds nothing')
    if state == FAILED:
        try:
            said = str(joint.errorOrWarningMessage or '')
        except (AttributeError, RuntimeError):
            said = ''
        said = ' '.join(said.split())
        raise ValueError('Fusion shows it as failed, so what it holds is not known' + (f' ({said})' if said else ''))


def is_locked(joint):
    try:
        return getattr(joint, 'isLocked', False) is True
    except RuntimeError:
        return False


def lock(row, notes):
    """A locked joint doesn't move until it is unlocked. Its limits can say so: both ends are set to
    where it stands, once that is known. What they were is named."""
    row['_locked'] = True
    angles = ANGLES.get(row['type'], ())
    own = [f"{bounds[0]:.6g} to {bounds[1]:.6g} {'degrees' if i in angles else 'mm'}"
           for i, bounds in enumerate(row['limits']) if bounds]
    notes.append('it is locked in Fusion, so its limits hold it where it stands'
                 + (f"; its own limits ({', '.join(own)}) were left out" if own else ''))


def stated_directions(motion, member, turn, *occurrences):
    """The direction that the motion states, once for each space it could be stated in: the top
    design's, the joint's component's, and the two parts'. Empty when Fusion doesn't state it or
    when the placements aren't known. Which space it is isn't confirmed."""
    placement = getattr(turn, 'placement', None)
    if placement is None:
        return []
    try:
        direction = unit(motion, member)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return []  # a joint that needs it is refused by name
    through = getattr(turn, 'through', None)
    return [direction] + [turned(matrix, direction) for matrix in
                          ([through] if through else []) + [placement(part) for part in occurrences]]


def one_direction(readings):
    """The direction, when every space it could be stated in gives the same one, else None."""
    if readings and all(math.dist(readings[0], other) <= 1e-7 for other in readings):
        return readings[0]
    return None


def confirmed(readings, axes):
    """The stated direction along one of these axes, or None when none is, or two readings differ."""
    found = [z for z in readings if any(abs(abs(_dot(z, axis)) - 1) <= 1e-10 for axis in axes)]
    return one_direction(found)


def settle_turn(row, readings):
    """The axis of a joint that turns, when its two sides name different ones as the parts stand.

    The parts turn about one line. It passes through both origins, which seat() checks, and the
    direction that Fusion states for the motion says which side's axis it follows.
    """
    fixed, moving = row['a'], row['b']
    if abs(abs(_dot(fixed['z'], moving['z'])) - 1) <= 1e-7:
        return
    z = confirmed(readings, (fixed['z'], moving['z']))
    if z is not None:
        along_direction((fixed, moving), z)


def settle_slide(row, shift, readings):
    """The direction of a slider whose two sides name different ones as the parts stand.

    A slider never turns its parts, so either could be meant. The travel shows it when it is long
    enough to tell them apart. `shift` is the joint's offset, which isn't travel.
    """
    fixed, moving = row['a'], row['b']
    choices = [fixed['z'], moving['z']]
    if math.dist(*choices) <= 1e-7:
        z = choices[0]
    else:
        travel = [p - q - o for p, q, o in zip(moving['point'], fixed['point'], shift)]
        misses = [math.dist(travel, [row['values'][0]*v for v in z]) for z in choices]
        if min(misses) > LENGTH:
            raise ValueError(MISMATCH)
        if max(misses) > 10*LENGTH:
            z = choices[misses.index(min(misses))]
        else:
            z = confirmed(readings, choices)
            if z is None:
                raise ValueError('its two sides give different slide directions, and it stands too close to '
                                 "zero to show which one it uses. Fusion's stated direction doesn't settle it")
    if z is fixed['z']:
        moving.update(z=list(z), x=list(fixed['x']))
    else:
        along_direction((fixed, moving), z)
    row['angle'] = 0.0  # it is in the way the parts stand, which this pair of axes keeps


def spread_offset(row, shift):
    """State the joint's offset along the axes of the frame as it is written."""
    fixed = row['a']
    z, x = fixed['z'], fixed['x']
    along = [_dot(shift, axis) for axis in (x, _cross(z, x), z)]
    along = [0.0 if abs(v) <= 1e-9 else v for v in along]
    row['offset'] = along[2]
    row.update({name: v for name, v in zip(('offset_x', 'offset_y'), along) if v})


def turn_with_offset(row, shift):
    """Let a joint turn about the fixed side's origin when its offset lies across the axis.

    Fusion turns the offset along with the moving part, which swings around that origin. SolidCraft
    keeps an offset still and would turn the part about the shifted point. So the moving side's
    origin takes the offset instead: the point of that part that stays on the axis.
    """
    fixed, moving = row['a'], row['b']
    z, turn = fixed['z'], math.radians(row['values'][0])
    across, along = _cross(z, shift), _dot(z, shift)
    now = [math.cos(turn)*s + math.sin(turn)*c + (1 - math.cos(turn))*along*n for s, c, n in zip(shift, across, z)]
    moving['point'] = [p - s for p, s in zip(moving['point'], now)]
    row['offset'] = 0.0


def check_flipped_origin(row, geometry, across, readings):
    """Refuse a joint origin with a flip or an angle where that leaves the motion open.

    `geometry` holds the two sides as Fusion gives them, the fixed one first. The moving side only
    has to have its axis on the same line. The fixed one says which way is positive, too.
    """
    changes = [changed_origin(side) for side in geometry]
    if row['type'] in ('rigid', 'ball') or not any(changes):
        return
    if across:
        raise ValueError(f'joint origin with {"a flip" if "flip" in changes else "an angle"} is not supported where '
                         "its X or Y axis is a direction of the motion: Fusion's axes for it aren't confirmed")
    if changes[0] != 'flip':
        return
    z = confirmed(readings, [row['a']['z']])
    if z is not None:
        row['a']['z'] = z
        return
    slid = dict(slider=0, cylindrical=1).get(row['type'])
    if row['as_built'] or slid is None or abs(row['values'][slid]) <= 10*LENGTH:
        raise ValueError("joint origin with a flip is not supported here: Fusion doesn't state which way "
                         'the joint counts as positive')
    # Standing away from zero, it shows its direction: seat() compares it with the parts.


def set_axes(row, motion, turn, sides, geometry, top, shift):
    """Give both frames of a joint the axes SolidCraft moves along, and check what they leave open."""
    kind, fixed, moving = row['type'], row['a'], row['b']
    as_built = row['as_built']
    axis, across = frame_axes(kind, motion)
    if kind in ('rigid', 'ball'):
        return
    readings = stated_directions(motion, AXIS[kind] + 'Vector', turn, *sides)
    offset, angle = row.get('offset', 0.0), row.get('angle', 0.0)
    if axis not in (2, CUSTOM) or across != (axis + 1) % 3:
        for frame in (fixed, moving):
            frame.update(acting(frame, axis, across))
    check_flipped_origin(row, geometry, kind in ACROSS or axis != 2, readings)
    if axis == CUSTOM:
        if kind == 'slider':
            if not top and one_direction(readings) is None:
                raise ValueError('slider joint inside a component: the custom slide direction cannot be placed in the design with certainty')
            custom_axis((fixed, moving), motion)
            if not as_built:
                row['angle'] = 0.0
        else:
            z = one_direction(readings)
            if z is None:
                raise ValueError(f"custom {AXIS[kind]} of a {_said(kind)} joint: it can't be told in whose space "
                                 "Fusion states its direction")
            along_direction((fixed, moving), z)
    if kind == 'planar' and across != 0:
        # The second slide follows from the other two axes, and only its value shows its sign.
        bounds, second = row['limits'][1], row['values'][1]
        if bounds and abs(bounds[0] + bounds[1]) > 1e-9 and (as_built or abs(second) <= 10*LENGTH):
            raise ValueError("planar joint with a limit on its secondary slide: Fusion doesn't state which "
                             'way that slide counts as positive')
    if as_built:
        return
    if kind == 'slider':
        if axis != CUSTOM and (axis != 2 or abs(abs(_dot(fixed['z'], moving['z'])) - 1) > 1e-7):
            settle_slide(row, shift, readings)
        elif axis == 2 and math.dist(shift, [offset*v for v in fixed['z']]) <= 1e-9:
            return  # its offset is along the slide already
        spread_offset(row, shift)
        return
    if axis != 2 and abs(angle) > 1e-9:
        raise ValueError(f"{_said(kind)} joint about another axis than Z with an angle: "
                         "the direction of that angle has not been measured")
    if axis == CUSTOM and abs(offset) > 1e-9:
        raise ValueError('custom rotation axis with an offset: the position of that axis has not been measured')
    if kind == 'planar':
        if axis != 2 or math.dist(shift, [offset*v for v in fixed['z']]) > 1e-9:
            spread_offset(row, shift)
        return
    if kind in ('revolute', 'cylindrical'):
        settle_turn(row, readings)
    if axis != 2:
        # The plain offset follows the geometry's primary axis, even when the motion doesn't.
        turn_with_offset(row, shift)


def hold_as_it_stands(row, joint, notes):
    """A rigid joint that Fusion solved holds its parts where they stand, whatever its frames say. When
    they don't fit that place, it becomes an as-built joint, which states nothing else."""
    if row['type'] != 'rigid' or row['as_built'] or health(joint) != HEALTHY:
        return row
    try:
        seat(dict(row, a=dict(row['a']), b=dict(row['b'])))
        return row
    except ValueError as exc:
        notes.append(f'its stated position and axes were left out ({exc}); it holds the parts where they stand')
    return dict(name=row['name'], type='rigid', a=row['a'], b=row['b'], as_built=True, _held=True)


def read_joint(joint, as_built=False, turn=None, top=False, notes=None):
    """A joint as Fusion states it, not checked yet. See origin() for turn."""
    if getattr(joint, 'isSuppressed', False):
        return None
    notes = [] if notes is None else notes
    refuse_broken(joint)
    motion = required(joint, 'jointMotion')
    kind = int(required(motion, 'jointType'))
    if kind < 0 or kind >= len(TYPES):
        raise ValueError(f'unsupported Fusion joint type {kind}')
    a, b = getattr(joint, 'occurrenceOne', None), getattr(joint, 'occurrenceTwo', None)
    if a is None or b is None:
        raise ValueError(f"{TYPES[kind]} joint: one side is on the top component itself, and such a joint can't be exported yet")
    geometry = ()
    if holds_only(joint, as_built):
        # Side `a` is occurrenceTwo; its part's own frame is stated in the space of the placements.
        placement = getattr(turn, 'placement', None)
        matrix = placement(b) if placement else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
        oa, ob = standing_frame(matrix, a), standing_frame(matrix, b)
    elif as_built:
        frame = required(joint, 'geometry')
        matrix = turn(frame, a, b) if callable(turn) else turn
        oa, ob = origin(frame, a, matrix), origin(frame, b, matrix)
        geometry = frame, frame
    else:
        one, two = required(joint, 'geometryOrOriginOne'), required(joint, 'geometryOrOriginTwo')
        oa = origin(one, a, turn(one, a) if callable(turn) else turn)
        ob = origin(two, b, turn(two, b) if callable(turn) else turn)
        geometry = two, one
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
            raise ValueError('the joint position is infinite or undefined')
        values.append(value)
    if limits:
        row.update(limits=limits, values=values)
        if row['type'] == 'ball':
            free_ball(row, notes)
        if is_locked(joint):
            lock(row, notes)
    if as_built:
        if any(abs(v) > 1e-9 for v in row.get('values', [])):
            rebase(row['type'], motion, limits, values)  # validate before mapping the slide axis
        row['_motion'] = motion
    shift = [0.0]*3
    if not as_built:
        row['flip'] = bool(required(joint, 'isFlipped'))  # checked below, then set by seat()
        for source, target, scale in [('offset', 'offset', 10), ('angle', 'angle', 180/math.pi)]:
            value = float(required(required(joint, source), 'value'))*scale
            if not math.isfinite(value):
                raise ValueError(f'nonfinite {source}')
            row[target] = value
        # Newer joints can also be moved and tilted across their axis. Moving a slider or a planar
        # joint so only shifts it. Any other joint would turn about another line.
        stated, unread = _sideways(joint)
        z, x = ob['z'], ob['x']
        across = [0.0, 0.0]
        if row['type'] in ('slider', 'planar'):
            across = [0.0 if member in unread else _param(getattr(joint, member, None), 10)
                      for member in ('offsetX', 'offsetY')]
            stated = [label for label in stated if not label.startswith('an offset')]
        shift = [across[0]*p + across[1]*q + row['offset']*r for p, q, r in zip(x, _cross(z, x), z)]
        sideways = stated, unread
        if any(sideways):
            row['_sideways'] = sideways
    set_axes(row, motion, turn, (a, b), geometry, top, shift)
    return hold_as_it_stands(row, joint, notes)
