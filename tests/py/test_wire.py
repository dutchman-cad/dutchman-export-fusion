from types import SimpleNamespace as NS
import pytest
from extract.wire import extract_wires
from extract.features import Unsupported, extract_base, extract_sweep
from fakes import nurbs, obj, pt


def wire(points, **kw):
    g = nurbs(controlPoints=[pt(*p) for p in points], degree=2,
            knots=[0,0,0,1,1,1], isPeriodic=False, isRational=False, **kw)
    edge = obj('BRepEdge', geometry=g)
    return NS(faces=[], edges=[edge]), edge


def test_exact_planar_wire_and_reference():
    body, edge = wire([(0,0,0),(1,1,0),(2,0,0)])
    ctx = NS()
    item = extract_base(NS(bodies=[body]), 'base', 'Path', False, ctx)
    spline = item['sketches'][0]['splines'][0]
    assert spline['degree'] == 2
    assert spline['knots'] == [0,0,0,1,1,1]
    assert len(spline['points']) == 3
    assert list(ctx.base_edge_refs.values()) == [('base-edge-1','s1')]


def test_nonplanar_path_refused_without_registering():
    body, _ = wire([(0,0,0),(1,0,0),(0,1,0),(0,0,1)])
    body.edges[0].geometry.degree = 3
    body.edges[0].geometry.knots = [0]*4+[1]*4
    ctx = NS()
    with pytest.raises(Unsupported, match='NurbsCurve3D: non-planar base-feature path'):
        extract_wires([body], 'base', 'Path', False, ctx)
    assert not hasattr(ctx, 'base_edge_refs')


def test_rational_quadratic_weights_preserved():
    body, _ = wire([(0,0,0),(1,1,0),(2,0,0)], weights=[1,.5,1])
    body.edges[0].geometry.isRational = True
    item = extract_wires([body], 'b', 'P', False, NS())
    assert item['sketches'][0]['splines'][0]['weights'] == [1,.5,1]


def test_periodic_refused():
    body, _ = wire([(0,0,0),(1,1,0),(2,0,0)])
    body.edges[0].geometry.isPeriodic = True
    with pytest.raises(Unsupported, match='nonperiodic'):
        extract_wires([body], 'b', 'P', False, NS())


def test_sweep_resolves_base_edge(monkeypatch):
    from extract import features
    from extract.common import token
    body, edge = wire([(0,0,0),(1,1,0),(2,0,0)])
    ctx = NS(sketch_ids={}, entity_ids={})
    extract_wires([body], 'base', 'Path', False, ctx)
    monkeypatch.setattr(features, '_profile_refs', lambda *_: ('profile', []))
    feature = NS(profile=None, path=[NS(entity=edge)], orientation=0, operation=3)
    item = extract_sweep(feature, 'sweep', 'Sweep', False, ctx)
    assert item['path'] == [{'sketch': 'base-edge-1', 'curve': 's1'}]


def test_line_and_arc_are_analytic():
    line = obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0,0,1), endPoint=pt(2,0,1)))
    arc = obj('BRepEdge', geometry=obj('Arc3D', center=pt(0,0,1), startPoint=pt(1,0,1),
              normal=pt(0,0,1), radius=1, startAngle=0, endAngle=1))
    item = extract_wires([NS(edges=[line,arc])], 'b', 'P', False, NS())
    assert item['sketches'][0]['lines'][0]['end'] == [20,0]
    assert item['sketches'][1]['arcs'][0]['radius_mm'] == 10
    assert item['sketches'][1]['plane']['origin'] == [0,0,10]


def test_sweep_snapshots_model_edge_chain(monkeypatch):
    from extract import features
    monkeypatch.setattr(features, '_profile_refs', lambda *_: ('profile', []))
    edges = [obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0,0,0), endPoint=pt(0,0,1))),
             obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0,0,1), endPoint=pt(1,0,1))),
             obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(1,0,1), endPoint=pt(1,1,1)))]
    ctx = NS(sketch_ids={}, entity_ids={})
    feature = NS(profile=None, path=[NS(entity=e) for e in edges], orientation=0, operation=3)
    item = extract_sweep(feature, 's', 'Sweep', False, ctx)
    assert item['orientation'] == 'parallel'
    assert item['path'] == [{'sketch': f's-path-{i}-edge-1', 'curve': 'e1'} for i in (1,2,3)]
    assert len(item['_path_sketches']) == 3
    assert item['_path_sketches'][1]['plane']['origin'] == [0,0,10]
    for snapshot, edge in zip(item['_path_sketches'], edges):
        plane = snapshot['plane']
        line = snapshot['lines'][0]
        for key, point in [('start', edge.geometry.startPoint), ('end', edge.geometry.endPoint)]:
            x, y = line[key]
            world = [o + x*u + y*v for o, u, v in
                     zip(plane['origin'], plane['x_dir'], plane['y_dir'])]
            assert world == pytest.approx([point.x*10, point.y*10, point.z*10])
    assert not hasattr(ctx, 'base_edge_refs')


def test_sweep_unknown_edge_geometry_refused_by_name(monkeypatch):
    from extract import features
    monkeypatch.setattr(features, '_profile_refs', lambda *_: ('profile', []))
    feature = NS(profile=None, path=[NS(entity=obj('BRepEdge', geometry=obj('Ellipse3D')))],
                 orientation=0, operation=3)
    with pytest.raises(Unsupported, match='base-feature path geometry Ellipse3D'):
        extract_sweep(feature, 's', 'Sweep', False, NS(sketch_ids={}, entity_ids={}))


@pytest.mark.parametrize('field,value,reason', [('taperAngle', 1.6, 'taper'),
    ('orientation', 2, 'orientation'), ('distanceOne', -.5, 'partial'), ('twistAngle', 26, '1440'),
    ('guideSurface', NS(), 'guide surface')])
def test_sweep_options_remain_named_refusals(field, value, reason):
    feature = NS(orientation=0)
    setattr(feature, field, value)
    with pytest.raises(Unsupported, match=reason):
        extract_sweep(feature, 's', 'Sweep', False, NS())


@pytest.mark.parametrize('model_edge', [False, True])
def test_sweep_timeline_inserts_path_snapshots(model_edge):
    import fakes
    from extract import extract_design
    profile = fakes.box_sketch()
    if model_edge:
        curve = obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0,0,0), endPoint=pt(0,0,1)))
    else:
        curve = fakes.sketch_line((0,0), (0,1), 'pathline')
        parent = fakes.fake_sketch('path', lines=[curve], plane='XZ')
        parent.name = 'Path'
        curve.parentSketch = parent
    feature = obj('SweepFeature', profile=fakes.profile_for(profile),
                  path=[NS(entity=curve)], orientation=0, operation=3)
    design = fakes.fake_design([fakes.timeline_object(profile, 'Profile'),
                                fakes.timeline_object(feature, 'Sweep')])
    timeline = extract_design(fakes.fake_app(), design)['timeline']
    assert [e['kind'] for e in timeline] == ['sketch', 'sketch', 'sweep']
    assert timeline[-1]['path'][0]['sketch'] == timeline[1]['id']
    assert '_path_sketches' not in timeline[-1]


@pytest.mark.parametrize('kind', ['Helix3D', 'Ellipse3D'])
def test_spatial_edge_kind_is_named(kind, monkeypatch):
    from extract import features
    monkeypatch.setattr(features, '_profile_refs', lambda *_: ('profile', []))
    edge = obj('BRepEdge', geometry=obj(kind))
    feature = NS(profile=None, path=[NS(entity=edge)], orientation=0)
    with pytest.raises(Unsupported, match='base-feature path geometry ' + kind):
        extract_sweep(feature, 's', 'Sweep', False, NS(sketch_ids={}, entity_ids={}))


def test_a_3d_path_curve_that_was_left_out_is_refused_with_its_reason(monkeypatch):
    from extract import features
    from extract.common import Context
    monkeypatch.setattr(features, '_profile_refs', lambda *_: ('profile', []))
    curve = obj('SketchCircle', token='round', parentSketch=NS(is3D=True, entityToken='space'))
    feature = NS(profile=None, path=[NS(entity=curve)], orientation=0)
    ctx = Context()
    ctx.curve_refusals['round'] = "the 3D curve SketchCircle can't be written"
    with pytest.raises(Unsupported, match="sweep path: the 3D curve SketchCircle can't be written"):
        extract_sweep(feature, 's', 'Sweep', False, ctx)


def test_an_unreadable_3d_sketch_registers_nothing():
    from extract.common import Context
    from extract.sketch import extract_sketch
    ctx = Context()
    with pytest.raises(Unsupported, match="3D sketch Spatial path: Fusion does not give all its curve shapes"):
        extract_sketch(NS(is3D=True), 'p', 'Spatial path', False, ctx)
    assert ctx.entity_ids == ctx.sketch_ids == {}
