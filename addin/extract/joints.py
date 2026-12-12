"""Lossless point-frame mapping for Fusion assembly joints (cm/radians to mm/degrees)."""
import math

TYPES = ('rigid', 'revolute', 'slider', 'cylindrical', 'pin_slot', 'planar', 'ball')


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


def origin(geometry, occurrence):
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
    if any(abs(o) > 0 for o in offsets):
        y = _cross(z, x)
        point = [point[i] + offsets[0]*x[i] + offsets[1]*y[i] + offsets[2]*z[i] for i in range(3)]
    return dict(occurrence=str(required(occurrence, 'name')), point=point, z=z, x=x)


def slide_axis(row, direction):
    """Rotate a frame so the requested slide axis becomes its Z (X->Z: x'=y, Y->Z: x'=z)."""
    if direction == 2:
        return row
    z, x = row['z'], row['x']
    y = _cross(z, x)
    row = dict(row)
    row['z'], row['x'] = (x, y) if direction == 0 else (y, z)
    return row


def limit(value, scale):
    if getattr(value, 'isRestValueEnabled', False):
        raise ValueError('joint rest limits are not supported')
    lo, hi = required(value, 'isMinimumValueEnabled'), required(value, 'isMaximumValueEnabled')
    if not lo and not hi:
        return None
    if not lo or not hi:
        raise ValueError('one-sided joint limits are not supported')
    bounds = [float(required(value, 'minimumValue'))*scale, float(required(value, 'maximumValue'))*scale]
    if not all(math.isfinite(v) for v in bounds) or bounds[0] > bounds[1]:
        raise ValueError('invalid joint limits')
    return bounds


def extract_joint(joint, as_built=False):
    if getattr(joint, 'isSuppressed', False):
        return None
    motion = required(joint, 'jointMotion')
    kind = int(required(motion, 'jointType'))
    if kind < 0 or kind >= len(TYPES):
        raise ValueError(f'unsupported Fusion joint type {kind}')
    # Slider axes are mapped below; other motion types still require Z.
    for attr in ('rotationAxis', 'slideDirection', 'normalDirection'):
        if kind == 2 and attr == 'slideDirection':
            continue
        if hasattr(motion, attr) and int(required(motion, attr)) != 2:
            raise ValueError(f'custom/non-Z {attr} is not supported')
    a, b = getattr(joint, 'occurrenceOne', None), getattr(joint, 'occurrenceTwo', None)
    if a is None or b is None:
        raise ValueError(f'{TYPES[kind]} joint root-component endpoint: root-local origin frames are not mapped yet')
    if as_built:
        frame = required(joint, 'geometry')
        oa, ob = origin(frame, a), origin(frame, b)
    else:
        oa = origin(required(joint, 'geometryOrOriginOne'), a)
        ob = origin(required(joint, 'geometryOrOriginTwo'), b)
    row = dict(name=str(joint.name), type=TYPES[kind], a=oa, b=ob, as_built=as_built)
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
        limits.append(limit(required(motion, attr), scale))
        value = float(required(motion, attr.replace('Limits', 'Value'))) * scale
        if not math.isfinite(value):
            raise ValueError('nonfinite joint position')
        values.append(value)
    if limits:
        row['limits'] = limits
    if as_built and any(abs(v) > 1e-9 for v in values):
        raise ValueError('as-built joint with nonzero motion requires rebased limits')
    if not as_built and values:
        row['values'] = values
    if not as_built:
        row['flip'] = bool(required(joint, 'isFlipped'))
        for source, target, scale in [('offset', 'offset', 10), ('angle', 'angle', 180/math.pi)]:
            value = float(required(required(joint, source), 'value'))*scale
            if not math.isfinite(value):
                raise ValueError(f'nonfinite {source}')
            row[target] = value
    if kind == 2:
        direction = getattr(motion, 'slideDirection', None)
        if direction is None:
            raise ValueError('slider slideDirection is unavailable')
        if direction not in (0, 1, 2):
            raise ValueError('slider slideDirection: custom slide direction coordinate mapping is not supported yet')
        if direction != 2:
            # These act in the original joint frame, before the slide-axis change.
            # Passing them through would instead apply them about/along the slide axis.
            if not as_built and (row['flip'] or row['offset'] != 0 or row['angle'] != 0):
                raise ValueError('non-Z slider with flip, origin offset, or angle is not supported yet; slider along X/Y with a joint offset or angle is not supported')
            for frame in (oa, ob):
                x, z = frame['x'], frame['z']
                y = [z[1]*x[2]-z[2]*x[1], z[2]*x[0]-z[0]*x[2],
                     z[0]*x[1]-z[1]*x[0]]
                # Cyclic permutations preserve handedness and positive travel.
                frame['x'], frame['z'] = (y, x) if direction == 0 else (z, y)
    return row
