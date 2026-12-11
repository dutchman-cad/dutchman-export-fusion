"""Lossless point-frame mapping for Fusion assembly joints (cm/radians to mm/degrees)."""
import math

TYPES = ('rigid', 'revolute', 'slider', 'cylindrical', 'pin_slot', 'planar', 'ball')


def vector(value, scale=1):
    result = [float(getattr(value, k)) * scale for k in ('x', 'y', 'z')]
    if not all(math.isfinite(v) for v in result):
        raise ValueError('nonfinite joint frame')
    return result


def origin(geometry, occurrence):
    # JointOrigin offsets are not part of JointGeometry: refusing prevents dropping them.
    if hasattr(geometry, 'geometry'):
        raise ValueError('JointOrigin references with independent offsets are not supported')
    return dict(occurrence=str(occurrence.name), point=vector(geometry.origin, 10),
                z=vector(geometry.primaryAxisVector), x=vector(geometry.secondaryAxisVector))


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
    for attr in ('rotationAxis', 'slideDirection', 'normalDirection'):
        if hasattr(motion, attr) and int(getattr(motion, attr)) != 2:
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
    return row
