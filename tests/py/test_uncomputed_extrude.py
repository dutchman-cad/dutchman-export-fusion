"""Trials of an uncomputed step use only the changed part's measured bodies."""
import pytest

from fakes import NS, pt, obj
from extract import uncomputed_extrude as reader
from extract.features import Unsupported
from test_unread import walls, flat


def signature(volume):
    return [(volume, 20., 6, (0., 0., 0.), (0., 0., 0., 1., 1., 1.))]


@pytest.mark.parametrize('after', [dict(a=signature(8), b=signature(9)), dict(b=signature(8))])
def test_several_or_removed_bodies_refused(after):
    with pytest.raises(Unsupported):
        reader.operation(dict(a=signature(10), b=signature(10)), after)


@pytest.mark.parametrize('count', [1, 2, 3])
@pytest.mark.parametrize('kind,volume,cap', [('cut', 8, True), ('cut', 8, False), ('join', 12, True)])
def test_measured_blind_through_and_join(monkeypatch, kind, volume, cap, count):
    profile = NS()
    feature = NS(isSolid=True, hasTwoExtents=False, isThinExtrude=False, profile=[profile] * count)
    outline = [(True, [dict(a=a, b=b) for a, b in zip(
        [[10, 5], [20, 5], [20, 25], [10, 25]], [[20, 5], [20, 25], [10, 25], [10, 5]])])]
    monkeypatch.setattr(reader.features, '_profile_refs', lambda p, c: ('s', ['p']))
    monkeypatch.setattr(reader.features, '_in_feature_space', lambda p, f, c: p)
    monkeypatch.setattr(reader.features, '_profile_frame', lambda p: (pt(0, 0, 0), pt(1, 0, 0), pt(0, 1, 0), pt(0, 0, 1)))
    monkeypatch.setattr(reader.extrude_taper, 'region_of', lambda *args: outline)
    monkeypatch.setattr(reader.extrude_ends, '_frame', lambda p: ([0, 0, 0], [0, 0, 1]))
    state = NS(after=False)
    before = NS(name='a', faces=[])
    end = flat(1, 2, .5, 2.5, 1)
    end.vertices = [NS(geometry=pt(x, y, 1)) for x, y in [(1, .5), (2, .5), (2, 2.5), (1, 2.5)]]
    sides = walls()
    for face in sides:
        face.vertices = [NS(geometry=p) for loop in face.loops for edge in loop.edges
                         for p in (edge.geometry.startPoint, edge.geometry.endPoint)]
    before.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(3, 3, 1))
    after = NS(name='a', boundingBox=before.boundingBox, faces=sides + ([end, flat(1, 2, .5, 2.5, 0)] if cap else []))
    monkeypatch.setattr(reader, '_read', lambda *args: ({'a': signature(volume if state.after else 10)}, {}))
    def roll(step, before):
        state.after = not before
        return True
    starts = NS(component=NS(), roll=roll, _present=lambda: [after if state.after else before])
    row = reader.measured(feature, 't1', 'Step', NS(), starts, NS())
    assert row['operation'] == kind
    assert row['extent']['distance_mm'] == (10 if cap else 11)
    assert state.after is False
    # A shifted outline cannot account for these walls.
    monkeypatch.setattr(reader.extrude_taper, 'region_of', lambda *args: [(True, [
        dict(a=[v+20 for v in p['a']], b=[v+20 for v in p['b']]) for p in outline[0][1]])])
    with pytest.raises(Unsupported):
        reader.measured(feature, 't1', 'Step', NS(), starts, NS())
    assert state.after is False


def test_first_reading_keeps_refusal(monkeypatch):
    monkeypatch.setattr(reader, "measured", lambda *args: {})
    refused = RuntimeError("original refusal")
    tried = []
    ctx = NS(tries=lambda name, why: tried.append((name, why)) or False)
    starts = NS(read_only=False, component=NS(), key='part', timeline=NS(markerPosition=2),
                roll=lambda *args: True)
    share = NS(unsure=False, owner='other', changed={'part': {'a'}}, gained=set(), blind=set())
    with pytest.raises(RuntimeError) as caught:
        reader.read(NS(), 't1', 'Step', ctx, starts, NS(entity=NS()), share, refused)
    assert caught.value is refused
    assert tried == [('Step', 'original refusal')]


def test_the_outline_from_the_faces_replaces_the_sketch_read_before_it():
    from extract import model
    ctx = NS(sketch_entries={})
    rows = [dict(id='t1', kind='sketch', name='Sketch1'), dict(id='t5', kind='extrude', sketch='t1')]
    timeline = list(rows)
    model._append_sketch(timeline, dict(id='t6_profile', kind='sketch', name='Sketch1',
                                        _more_sketches=[dict(id='t6_profile_3d', kind='sketch_3d')]), ctx)
    faces = dict(id='t6_profile', kind='sketch', name='Model face profile', visible=False)
    model._append_sketch(timeline, faces, ctx)
    # Two sketches under one id left the first in the saved design, shown although Fusion hides it.
    assert timeline == [*rows, faces]
    assert ctx.sketch_entries['t6_profile'] is faces


def test_no_reading_uses_no_try(monkeypatch):
    def fail(*args):
        raise Unsupported("its side faces don't fit the profile")
    monkeypatch.setattr(reader, "measured", fail)
    tried = []
    ctx = NS(tries=lambda *args: tried.append(args))
    starts = NS(read_only=False, component=NS(), key='part', timeline=NS(markerPosition=2),
                roll=lambda *args: True)
    share = NS(unsure=False, owner='other', changed={'part': {'a'}}, gained=set(), blind=set())
    with pytest.raises(Unsupported):
        reader.read(NS(), 't1', 'Step', ctx, starts, NS(entity=NS()), share, Unsupported('refused'))
    assert not tried


@pytest.mark.parametrize('arc', [False, True])
def test_round_wall_matches_one_of_several_outlines(arc):
    frame = dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0])
    pieces = [dict(center=[x, 0], radius=2) for x in (0, 10, 20)]
    if arc:
        for piece in pieces:
            piece.update(a=[piece['center'][0]+2, 0], b=[piece['center'][0]-2, 0], turn=1)
    outlines = [[(True, [piece])] for piece in pieces]
    for x in (0, 10, 20):
        face = NS(geometry=obj('Cylinder', axis=pt(0, 0, 1), origin=pt(x/10, 0, 0), radius=.2),
                  vertices=[NS(geometry=pt(x/10, .2, z)) for z in (0, 1)])
        assert reader._fits(face, outlines, frame, [0, 0, 1], [])
    face.geometry.radius = .3
    assert not reader._fits(face, outlines, frame, [0, 0, 1], [])


@pytest.mark.parametrize('rounds,join,miss', [(True, False, False), (False, False, False),
                                             (False, False, True), (False, True, False)])
def test_several_real_outlines(monkeypatch, rounds, join, miss):
    count = 3 if rounds else 2
    profiles = list(range(count + int(miss)))
    outlines, sides = [], []
    for i in profiles:
        x = i * 10
        curved = dict(center=[x, 0], radius=2)
        if not rounds:
            curved.update(a=[x+2, 0], b=[x-2, 0], turn=1)
        loop = [curved] if rounds else [curved, dict(a=[x-2, 0], b=[x+2, 0])]
        outlines.append([(True, loop)])
        if miss and i == count:
            continue
        sides.append(NS(geometry=obj('Cylinder', origin=pt(x/10, 0, 0), radius=.2,
                                     axis=pt(0, 0, 1)),
                        vertices=[NS(geometry=pt(x/10, .2, z)) for z in (0, 1)]))
        if not rounds:
            sides.append(NS(geometry=obj('Plane', normal=pt(0, 1, 0)),
                            vertices=[NS(geometry=pt((x+d)/10, 0, z))
                                      for d in (-2, 2) for z in (0, 1)]))
    box = NS(minPoint=pt(-1, -1, 0), maxPoint=pt(4, 1, 1))
    before = NS(name='a', faces=[], boundingBox=box)
    caps = [flat(-.2, .2, 0, .2, 1)]
    if join:
        caps.append(flat(-.2, .2, 0, .2, 0))
    if rounds:
        caps = []
    after = NS(name='a', faces=sides+caps, boundingBox=box)
    state = NS(after=False)
    def roll(step, before):
        state.after = not before
        return True
    starts = NS(component=NS(), roll=roll, _present=lambda: [after if state.after else before])
    monkeypatch.setattr(reader, '_read', lambda *a: ({'a': signature(
        (12 if join else 8) if state.after else 10)}, {}))
    monkeypatch.setattr(reader.features, '_profile_refs', lambda p, c: ('s', ['p'+str(i) for i in p]))
    monkeypatch.setattr(reader.features, '_in_feature_space', lambda p, *a: p)
    monkeypatch.setattr(reader.features, '_profile_frame', lambda p: (
        pt(0, 0, 0), pt(1, 0, 0), pt(0, 1, 0), pt(0, 0, 1)))
    monkeypatch.setattr(reader.extrude_ends, '_frame', lambda p: ([0, 0, 0], [0, 0, 1]))
    monkeypatch.setattr(reader.extrude_taper, 'region_of', lambda p, *a: outlines[p])
    feature = NS(isSolid=True, hasTwoExtents=False, isThinExtrude=False, profile=profiles)
    row = reader.measured(feature, 't1', 'Step', NS(), starts, NS())
    assert len(row['profiles']) == len(profiles)
    assert row['operation'] == ('join' if join else 'cut')
    assert row['start_offset_mm'] == 0
    assert row['extent']['distance_mm'] == (11 if rounds else 10)
    assert not state.after

    # A new cylindrical wall with no matching radius must not consume a trial.
    sides[0].geometry.radius = .3
    tried = []
    starts.read_only, starts.key = False, 'part'
    starts.timeline = NS(markerPosition=2)
    ctx = NS(tries=lambda *args: tried.append(args) or True)
    share = NS(unsure=False, owner='other', changed={'part': {'a'}}, gained=set(), blind=set())
    with pytest.raises(Unsupported):
        reader.read(feature, 't1', 'Step', ctx, starts, NS(entity=feature), share, Unsupported('refused'))
    assert not tried and not state.after


def test_slanted_line_wall():
    frame = dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0])
    outline = [(True, [dict(a=[0, 0], b=[10, 10])])]
    spots = [[0, 0, 0], [10, 10, 0], [10, 10, 5], [0, 0, 5]]
    face = NS(geometry=obj('Plane', normal=pt(1, -1, 0)),
              vertices=[NS(geometry=pt(*(v/10 for v in p))) for p in spots])
    assert reader._fits(face, [outline], frame, [0, 0, 1], spots)
