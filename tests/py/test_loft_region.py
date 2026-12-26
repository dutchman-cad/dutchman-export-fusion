"""Trimmed section outlines use the region pieces, only in a trial."""
import math

import pytest

from extract import loft_ends
from extract.common import Context
from extract.features import Unsupported
from fakes import NS, obj, pt


def section(lines, pieces):
    names = [str(i) for i in range(len(pieces))]
    sketch = {'lines': [dict(id=name, start=a, end=b) for name, (a, b) in zip(names, lines)]}
    row = {'profiles': [{'loops': [{'curves': names}]}]}
    profile = NS(profileLoops=[NS(profileCurves=[NS(geometry=g) for g in pieces])])
    return sketch, row, profile


def line(a, b):
    return obj('Line3D', startPoint=pt(*a), endPoint=pt(*b))


def rectangle(gap=0):
    corners = [(0, 0), (2, 0), (2, 1), (0, 1)]
    pairs = list(zip(corners, corners[1:] + corners[:1]))
    long = [([10*(2*a-b) for a, b in zip(p, q)], [10*(2*b-a) for a, b in zip(p, q)]) for p, q in pairs]
    pieces = [line(a, b) for a, b in pairs]
    pieces[-1].endPoint = pt(gap, 0)
    return section(long, pieces)


def test_crossing_lines_are_only_read_in_trial():
    sketch, row, profile = rectangle()
    ctx = Context()
    with pytest.raises(Unsupported, match='goes on past its region'):
        loft_ends.section_outline(sketch, row, profile, '', ctx, 'Section')
    assert ctx.tried == ['Section']
    ctx.trying = True
    outline = loft_ends.section_outline(sketch, row, profile, '', ctx, 'Section')
    assert [piece[1][0] for piece in outline] == [[0, 0], [20, 0], [20, 10], [0, 10]]
    assert loft_ends._area(outline) == 200


def test_half_circle_uses_arc_piece():
    arc = obj('Arc3D', evaluator=NS(
        getParameterExtents=lambda: (True, 0, math.pi),
        getPointAtParameter=lambda t: (True, pt(math.cos(t), math.sin(t)))))
    sketch, row, profile = section([([-20, 0], [20, 0])], [line((-1, 0), (1, 0)), arc])
    sketch['circles'] = [dict(id='1', center=[0, 0], radius_mm=10)]
    ctx = Context()
    ctx.trying = True
    outline = loft_ends.section_outline(sketch, row, profile, '', ctx, 'Section')
    assert [piece[0] for piece in outline] == ['lines', 'arcs']
    assert outline[1][1][3] == pytest.approx([0, 10])


@pytest.mark.parametrize('unreadable', [False, True])
def test_bad_piece_keeps_refusal(unreadable):
    sketch, row, profile = rectangle(gap=.1)
    if unreadable:
        profile.profileLoops[0].profileCurves[0].geometry = NS()
    ctx = Context()
    ctx.trying = True
    with pytest.raises(Unsupported, match='goes on past its region'):
        loft_ends.section_outline(sketch, row, profile, '', ctx, 'Section')
    assert not ctx.tried


def test_plain_section_does_not_need_piece_data():
    sketch, row, _ = rectangle()
    sketch['lines'] = [dict(id=str(i), start=a, end=b) for i, (a, b) in enumerate(
        [([0, 0], [20, 0]), ([20, 0], [20, 10]), ([20, 10], [0, 10]), ([0, 10], [0, 0])])]
    ctx = Context()
    assert loft_ends.section_outline(sketch, row, None, '', ctx, 'Section') == loft_ends._outline(sketch, row, '')
    assert not ctx.tried
