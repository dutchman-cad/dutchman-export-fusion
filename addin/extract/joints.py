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


def origin(geometry, occurrence):
    # JointOrigin offsets are not part of JointGeometry: refusing prevents dropping them.
    if hasattr(geometry, 'geometry'):
        raise ValueError('JointOrigin references with independent offsets are not supported')
    return dict(occurrence=str(required(occurrence, 'name')), point=vector(required(geometry, 'origin'), 10),
                z=vector(required(geometry, 'primaryAxisVector')), x=vector(required(geometry, 'secondaryAxisVector')))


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
    # Other axis choices need a frame permutation; never discard the requested axis.
    for attr in ('rotationAxis', 'slideDirection', 'normalDirection'):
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
    return row
