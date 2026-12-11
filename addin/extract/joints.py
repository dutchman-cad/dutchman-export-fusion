"""Lossless point-frame mapping for Fusion assembly joints (cm/radians to mm/degrees)."""
import math

TYPES = ('rigid', 'revolute', 'slider', 'cylindrical', 'pin_slot', 'planar', 'ball')


def vector(value, scale=1):
    result = [float(getattr(value, k)) * scale for k in ('x', 'y', 'z')]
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
    point = vector(geometry.origin, 10)
    z = vector(geometry.primaryAxisVector)
    x = vector(geometry.secondaryAxisVector)
    if any(abs(o) > 0 for o in offsets):
        y = _cross(z, x)
        point = [point[i] + offsets[0]*x[i] + offsets[1]*y[i] + offsets[2]*z[i] for i in range(3)]
    return dict(occurrence=str(occurrence.name), point=point, z=z, x=x)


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
    lo, hi = value.isMinimumValueEnabled, value.isMaximumValueEnabled
    if not lo and not hi:
        return None
    if not lo or not hi:
        raise ValueError('one-sided joint limits are not supported')
    bounds = [float(value.minimumValue)*scale, float(value.maximumValue)*scale]
    if not all(math.isfinite(v) for v in bounds) or bounds[0] > bounds[1]:
        raise ValueError('invalid joint limits')
    return bounds


def extract_joint(joint, as_built=False):
    if getattr(joint, 'isSuppressed', False):
        raise ValueError('suppressed joint is not supported')
    motion = joint.jointMotion
    kind = int(motion.jointType)
    if kind < 0 or kind >= len(TYPES):
        raise ValueError(f'unsupported Fusion joint type {kind}')
    # Other axis choices need a frame permutation; never discard the requested axis.
    slide = 2
    for attr in ('rotationAxis', 'slideDirection', 'normalDirection'):
        if hasattr(motion, attr) and int(getattr(motion, attr)) != 2:
            if attr == 'slideDirection' and TYPES[kind] == 'slider' and int(motion.slideDirection) in (0, 1):
                slide = int(motion.slideDirection)
                continue
            raise ValueError(f'custom/non-Z {attr} is not supported')
    a, b = joint.occurrenceOne, joint.occurrenceTwo
    if a is None or b is None:
        raise ValueError('root-component joint endpoint is not supported')
    if as_built:
        frame = joint.geometry
        oa, ob = origin(frame, a), origin(frame, b)
    else:
        oa = origin(joint.geometryOrOriginOne, a)
        ob = origin(joint.geometryOrOriginTwo, b)
    if slide != 2:
        oa, ob = slide_axis(oa, slide), slide_axis(ob, slide)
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
        limits.append(limit(getattr(motion, attr), scale))
        value = float(getattr(motion, attr.replace('Limits', 'Value'))) * scale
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
        row['flip'] = bool(joint.isFlipped)
        for source, target, scale in [('offset', 'offset', 10), ('angle', 'angle', 180/math.pi)]:
            value = float(getattr(joint, source).value)*scale
            if not math.isfinite(value):
                raise ValueError(f'nonfinite {source}')
            row[target] = value
        if slide != 2 and (abs(row['offset']) > 1e-12 or abs(row['angle']) > 1e-12):
            # Joint offset and angle act about the original Z, which is no longer the frame's Z.
            raise ValueError('slider along X/Y with a joint offset or angle is not supported')
    return row
