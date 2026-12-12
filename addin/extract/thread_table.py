"""Verified cosmetic class diameters in mm.

Only the M20x2.5 / 6g row has live Fusion evidence. Extend this table only
with class data and a shape comparison; an absent row must remain a refusal.
The diameter is the class major diameter, not the nominal designation size.
"""

_MAJOR_DIAMETERS = {('ISO Metric profile', 'M20x2.5', '6g'): 19.7905}


def major_diameter(standard, designation, thread_class):
    return _MAJOR_DIAMETERS.get((standard, designation, thread_class))
