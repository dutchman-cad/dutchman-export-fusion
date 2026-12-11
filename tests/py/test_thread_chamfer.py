"""Fusion-specific catalogue mapping and exactness boundaries."""
import math

import pytest

from extract.features import Unsupported, extract_chamfer, extract_thread
from fakes import NS, obj, pt


def thread(**changes):
    values = dict(isModeled=False, isFullLength=True,
                  threadedFaces=[obj('BRepFace', geometry=obj('Cylinder'),
                                     body=NS(name='Body1'), pointOnFace=pt(0.3175, 0, 1))],
                  threadInfo=NS(threadType='ANSI Unified Screw Threads',
                                threadDesignation='1/4-20 UNC', threadClass='2A',
                                isRightHanded=True))
    values.update(changes)
    return obj('ThreadFeature', **values)


@pytest.mark.parametrize('modeled', [False, True])
def test_unified_catalogue_is_preserved(modeled):
    item = extract_thread(thread(isModeled=modeled), 't', 'Unified', False, None)
    assert item['parameters'] == dict(faces=[dict(body='Body1', point=[3.175, 0, 10])],
                                     designation='1/4-20 UNC', modeled=modeled,
                                     hand='right', **{'class': '2A'})


@pytest.mark.parametrize('changes,reason', [
    ({'isFullLength': False, 'threadLength': 1, 'threadOffset': 0.2}, 'partial length'),
    ({'isFullLength': 1}, 'full length'),
    ({'isModeled': 1}, 'isModeled'),
    ({'threadedFaces': []}, 'no threadedFaces'),
])
def test_thread_refuses_uncertain_geometry(changes, reason):
    with pytest.raises(Unsupported, match='ThreadFeature Named:.*' + reason):
        extract_thread(thread(**changes), 't', 'Named', False, None)


@pytest.mark.parametrize('designation,standard,right,reason', [
    ('', 'ISO Metric profile', True, 'empty threadDesignation'),
    ('M10', 'Unknown catalogue', True, 'standard Unknown catalogue'),
    ('M10', 'ISO Metric profile', 'false', 'handedness'),
])
def test_thread_refuses_catalogue_defaults(designation, standard, right, reason):
    feature = thread(threadInfo=NS(threadType=standard, threadDesignation=designation,
                                  threadClass='6g', isRightHanded=right))
    with pytest.raises(Unsupported, match=reason):
        extract_thread(feature, 't', 'Named', False, None)


def chamfer(**changes):
    values = dict(edgeSets=[obj('EqualDistanceChamferEdgeSet', distance=0.1,
                               edges=[obj('BRepEdge', pointOnEdge=pt(0, 1.5, 1))],
                               isTangentChain=True)])
    values.update(changes)
    return obj('ChamferFeature', **values)


def test_chamfer_preserves_tangent_chain():
    item = extract_chamfer(chamfer(), 'c', 'Chain', False, None)
    assert item['tangent_chain'] is True
    assert item['distance_mm'] == 1


def test_corner_setback_is_named_refusal():
    with pytest.raises(Unsupported, match='ChamferFeature Corner: corner setbacks'):
        extract_chamfer(chamfer(setbackVertices=[NS()]), 'c', 'Corner', False, None)


@pytest.mark.parametrize('distance', [0, -1, math.inf, math.nan])
def test_invalid_chamfer_distance(distance):
    feature = chamfer()
    feature.edgeSets[0].distance = distance
    with pytest.raises(Unsupported, match='ChamferFeature Bad: distance'):
        extract_chamfer(feature, 'c', 'Bad', False, None)
