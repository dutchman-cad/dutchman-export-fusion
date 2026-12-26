"""Trials of an uncomputed step use only the changed part's measured bodies."""
import pytest

from fakes import NS, pt
from extract import uncomputed_extrude as reader
from extract.features import Unsupported
from test_unread import walls, flat


def signature(volume):
    return [(volume, 20., 6, (0., 0., 0.), (0., 0., 0., 1., 1., 1.))]


@pytest.mark.parametrize('after', [dict(a=signature(8), b=signature(9)), dict(b=signature(8))])
def test_several_or_removed_bodies_refused(after):
    with pytest.raises(Unsupported):
        reader.operation(dict(a=signature(10), b=signature(10)), after)


@pytest.mark.parametrize('kind,volume,cap', [('cut', 8, True), ('cut', 8, False), ('join', 12, True)])
def test_measured_blind_through_and_join(monkeypatch, kind, volume, cap):
    profile = NS()
    feature = NS(isSolid=True, hasTwoExtents=False, isThinExtrude=False, profile=[profile])
    outline = [(True, [dict(a=a, b=b) for a, b in zip(
        [[10, 5], [20, 5], [20, 25], [10, 25]], [[20, 5], [20, 25], [10, 25], [10, 5]])])]
    monkeypatch.setattr(reader.features, '_profile_refs', lambda p, c: ('s', ['p']))
    monkeypatch.setattr(reader.features, '_in_feature_space', lambda p, f, c: p)
    monkeypatch.setattr(reader.features, '_profile_frame', lambda p: (pt(0, 0, 0), pt(1, 0, 0), pt(0, 1, 0), pt(0, 0, 1)))
    monkeypatch.setattr(reader.extrude_taper, 'region_of', lambda *args: outline)
    state = NS(after=False)
    before = NS(name='a', faces=[])
    end = flat(1, 2, .5, 2.5, 1)
    end.vertices = [NS(geometry=pt(x, y, 1)) for x, y in [(1, .5), (2, .5), (2, 2.5), (1, 2.5)]]
    sides = walls()
    for face in sides:
        face.vertices = [NS(geometry=p) for loop in face.loops for edge in loop.edges
                         for p in (edge.geometry.startPoint, edge.geometry.endPoint)]
    after = NS(name='a', faces=sides + ([end] if cap else []))
    monkeypatch.setattr(reader, '_read', lambda *args: ({'a': signature(volume if state.after else 10)}, {}))
    def roll(step, before):
        state.after = not before
        return True
    starts = NS(component=NS(), roll=roll, _present=lambda: [after if state.after else before])
    row = reader.measured(feature, 't1', 'Step', NS(), starts, NS())
    assert row['operation'] == kind
    assert row['extent']['distance_mm'] == (10 if cap else 12)
    assert state.after is False
    # A shifted outline cannot account for these walls.
    monkeypatch.setattr(reader.extrude_taper, 'region_of', lambda *args: [(True, [
        dict(a=[v+20 for v in p['a']], b=[v+20 for v in p['b']]) for p in outline[0][1]])])
    with pytest.raises(Unsupported):
        reader.measured(feature, 't1', 'Step', NS(), starts, NS())
    assert state.after is False


def test_first_reading_keeps_refusal():
    refused = RuntimeError("original refusal")
    tried = []
    ctx = NS(tries=lambda name, why: tried.append((name, why)) or False)
    starts = NS(read_only=False, component=NS(), key='part')
    share = NS(unsure=False, owner='other', changed={'part': {'a'}}, gained=set(), blind=set())
    with pytest.raises(RuntimeError) as caught:
        reader.read(NS(), 't1', 'Step', ctx, starts, NS(), share, refused)
    assert caught.value is refused
    assert tried == [('Step', 'original refusal')]
