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


def external_tolerances(pitch, grade, position):
    """Return (es, Td) in micrometres for external major diameter."""
    deviation = {'e': 50, 'f': 30, 'g': 15, 'h': 0}
    factors = {4: .63, 6: 1, 8: 1.6}
    if (grade not in factors or position not in deviation
            or not math.isfinite(pitch) or pitch <= 0):
        return None
    es = 0 if position == 'h' else -_iso_round(deviation[position] + 11 * pitch)
    td6 = 180 * pitch ** (2 / 3) - 3.15 / math.sqrt(pitch)
    if td6 <= 0:
        return None
    return es, _iso_round(td6 * factors[grade])


def major_diameter(standard, designation, thread_class):
    if standard != 'ISO Metric profile':
        return None
    match = re.fullmatch(r'M([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*([0-9]+(?:\.[0-9]+)?)',
                         designation)
    # A two-part class lists pitch diameter first and major diameter second.
    cls = re.fullmatch(r'(?:[0-9]+[efgh])?([468])([efgh])', thread_class)
    if match is None or cls is None:
        return None
    diameter, pitch = map(float, match.groups())
    if not math.isfinite(diameter) or diameter <= pitch:
        return None
    tolerances = external_tolerances(pitch, int(cls[1]), cls[2])
    if tolerances is None:
        return None
    es, td = tolerances
    return diameter + (es - td / 2) / 1000


# Pitches of the ISO 965-1 tolerance table, up to 6 mm.
_PITCHES = (.2, .25, .3, .35, .4, .45, .5, .6, .7, .75, .8, 1, 1.25, 1.5, 1.75,
            2, 2.5, 3, 3.5, 4, 4.5, 5, 5.5, 6)
# The table has no TD1 for a grade below these pitches.
_TD1_MIN_PITCH = {4: .2, 5: .2, 6: .3, 7: .5, 8: .8}
# Where the table differs from the rounded TD1 formula, the table applies
# (micrometres, by pitch and grade). None: the two may differ and we have no
# confirmed table value, so the class is refused.
_TD1_TABLE = {(.5, 4): 90, (.5, 5): 112, (.5, 6): 140, (.5, 7): 180,
              (1, 4): 150, (1, 5): 190, (1, 7): 300, (1.5, 5): 236, (2.5, 6): 450,
              (.25, 5): None, (1.5, 8): None, (4.5, 7): None, (6, 8): None}
# EI for position G, where the table differs from the rounded formula.
_EI_TABLE = {.75: 22}


def internal_tolerances(pitch, grade, position):
    """Return (EI, TD1) in micrometres for internal minor diameter."""
    factors = {4: .63, 5: .8, 6: 1, 7: 1.25, 8: 1.6}
    if (grade not in factors or position not in ('G', 'H')
            or pitch not in _PITCHES or pitch < _TD1_MIN_PITCH[grade]):
        return None
    ei = 0 if position == 'H' else _EI_TABLE.get(pitch, _iso_round(15 + 11 * pitch))
    td6 = 433 * pitch - 190 * pitch ** 1.22 if pitch <= .8 else 230 * pitch ** .7
    td1 = _TD1_TABLE.get((pitch, grade), _iso_round(td6 * factors[grade]))
    return None if td1 is None else (ei, td1)


def minor_diameter(standard, designation, thread_class):
    """Middle of the internal minor-diameter zone, or None when it isn't covered."""
    if standard != 'ISO Metric profile':
        return None
    match = re.fullmatch(r'M([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*([0-9]+(?:\.[0-9]+)?)',
                         designation)
    # A two-part class lists pitch diameter first and minor diameter second.
    cls = re.fullmatch(r'(?:[0-9]+[GH])?([4-8])([GH])', thread_class)
    if match is None or cls is None:
        return None
    diameter, pitch = map(float, match.groups())
    tolerances = internal_tolerances(pitch, int(cls[1]), cls[2])
    # D1 = D - 2 * 5/8 * H with H = sqrt(3)/2 * P, to whole micrometres. The
    # shortened factor 1.0825 would put M6x1 on a rounding tie.
    basic = round(diameter - 5 * math.sqrt(3) / 8 * pitch, 3)
    if tolerances is None or not math.isfinite(diameter) or basic <= 0:
        return None
    ei, td1 = tolerances
    return basic + (ei + td1 / 2) / 1000
