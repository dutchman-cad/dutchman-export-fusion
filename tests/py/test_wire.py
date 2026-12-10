from types import SimpleNamespace as NS
import pytest
from extract.wire import extract_wires
from extract.features import Unsupported, extract_base, extract_sweep
from fakes import obj, pt


def wire(points, **kw):
    g = obj('NurbsCurve3D', controlPoints=[pt(*p) for p in points], degree=2,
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
    assert list(ctx.base_edge_refs.values()) == [('base-edge-1','e1')]


def test_nonplanar_path_refused_without_registering():
    body, _ = wire([(0,0,0),(1,0,0),(0,1,0),(0,0,1)])
    body.edges[0].geometry.degree = 3
    body.edges[0].geometry.knots = [0]*4+[1]*4
    ctx = NS()
    with pytest.raises(Unsupported, match='non-planar base-feature path'):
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
    assert item['path'] == [{'sketch': 'base-edge-1', 'curve': 'e1'}]


def test_line_and_arc_are_analytic():
    line = obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0,0,1), endPoint=pt(2,0,1)))
    arc = obj('BRepEdge', geometry=obj('Arc3D', center=pt(0,0,1), startPoint=pt(1,0,1),
              normal=pt(0,0,1), radius=1, startAngle=0, endAngle=1))
    item = extract_wires([NS(edges=[line,arc])], 'b', 'P', False, NS())
    assert item['sketches'][0]['lines'][0]['end'] == [20,0]
    assert item['sketches'][1]['arcs'][0]['radius_mm'] == 10
    assert item['sketches'][1]['plane']['origin'] == [0,0,10]
