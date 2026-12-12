"""ISO 965-1 external major-diameter tolerance-zone midpoints, in mm."""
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
