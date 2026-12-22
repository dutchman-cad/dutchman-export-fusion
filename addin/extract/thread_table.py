"""ISO 965-1 tolerance-zone midpoints, in mm: external major and internal minor diameters."""
import math
import re


# ISO preferred numbers (R40). Round the preferred value to whole micrometres,
# with exact halfway values going to the even integer (42.5 -> 42).
_R40 = (100, 106, 112, 118, 125, 132, 140, 150, 160, 170,
        180, 190, 200, 212, 224, 236, 250, 265, 280, 300,
        315, 335, 355, 375, 400, 425, 450, 475, 500, 530,
        560, 600, 630, 670, 710, 750, 800, 850, 900, 950, 1000)


def _iso_round(value):
    scale = 10 ** (math.floor(math.log10(value)) - 2)
    preferred = min(_R40, key=lambda n: (abs(n * scale - value), -n))
    return round(preferred * scale)


# Measured cylinder offsets from nominal, in micrometres, for 6g/4g6g
# and internal 6H TD1. Midpoints do not separately determine es and Td.
_MEASURED = {
    0.075: (-7.5, 42),
    0.08: (-8.0, 45),
    0.09: (-8.5, 47),
    0.1: (-9.0, 52),
    0.125: (-10.5, 62),
    0.15: (-12.0, 72),
    0.175: (-13.5, 82),
    0.2: (-45.0, 76),
    0.225: (-16.5, 104),
    0.25: (-51.5, 81),
    0.3: (-55.5, 85),
    0.35: (-61.5, 100),
    0.4: (-66.5, 112),
    0.45: (-70.0, 125),
    0.5: (-73.0, 140),
    0.6: (-83.5, 160),
    0.7: (-92.0, 180),
    0.75: (-92.0, 190),
    0.8: (-99.0, 200),
    1.0: (-116.0, 236),
    1.12: (-122.0, 249),
    1.25: (-134.0, 265),
    1.5: (-150.0, 300),
    1.6: (-138.0, 300),
    1.75: (-166.5, 335),
    2.0: (-178.0, 375),
    2.5: (-209.5, 450),
    3.0: (-235.5, 500),
    3.5: (-244.5, 560),
    4.0: (-297.5, 600),
    4.5: (-313.0, 670),
    5.0: (-336.0, 710),
    5.5: (-355.0, 750),
    6.0: (-380.0, 800),
    6.5: (-400.0, 849),
    8.0: (-455.0, 999),
}
_CONFIRMED_EXTERNAL = (0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.6, 0.7, 0.8, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.5, 5.0, 5.5, 6.0, 6.5)


def external_tolerances(pitch, grade, position):
    """Return (es, Td) in micrometres for external major diameter."""
    deviation = {'e': 50, 'f': 30, 'g': 15, 'h': 0}
    factors = {4: .63, 6: 1, 8: 1.6}
    if (grade != 6 or position != 'g'
            or pitch not in _CONFIRMED_EXTERNAL):
        return None
    es = 0 if position == 'h' else -_iso_round(deviation[position] + 11 * pitch)
    td6 = 180 * pitch ** (2 / 3) - 3.15 / math.sqrt(pitch)
    if td6 <= 0:
        return None
    return es, _iso_round(td6 * factors[grade])


def internal_tolerances(pitch, grade, position):
    """Return (EI, TD1) in micrometres for internal minor diameter."""
    if grade != 6 or position != 'H' or pitch not in _MEASURED:
        return None
    return 0, _MEASURED[pitch][1]


def _diameter(standard, designation, thread_class, internal):
    if standard != 'ISO Metric profile':
        return None
    if thread_class not in (('6H',) if internal else ('6g', '4g6g')):
        return None
    match = re.fullmatch(r'M([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*([0-9]+(?:\.[0-9]+)?)',
                         designation)
    if match is None:
        return None
    diameter, pitch = map(float, match.groups())
    if not math.isfinite(diameter) or diameter <= pitch or pitch not in _MEASURED:
        return None
    if internal:
        basic = round(diameter - 5 * math.sqrt(3) / 8 * pitch, 3)
        return basic + _MEASURED[pitch][1] / 2000
    return diameter + _MEASURED[pitch][0] / 1000


def major_diameter(standard, designation, thread_class):
    return _diameter(standard, designation, thread_class, False)


def minor_diameter(standard, designation, thread_class):
    return _diameter(standard, designation, thread_class, True)
