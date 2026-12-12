from fakes import NS, pt
from extract.drawing import extract_drawing
from test_extract import box_design, validate
from extract import extract_design
import fakes


def fixture():
    source = NS(name='Part')
    view = NS(name='Front', objectType='adsk::drawing::BaseDrawingView',
              referencedDocument=source, orientation='FrontViewOrientation',
              scale=0.5, position=pt(10, 8))
    sheet = NS(name='Main', width=42, height=29.7,
               drawingViews=[view], drawingDimensions=[])
    drawing = NS(projectionAngle='ThirdAngleProjection', sheets=[sheet])
    return drawing, sheet, view


def extract(drawing):
    design, _ = box_design()
    return extract_drawing(fakes.fake_app(), NS(name='Drawing'), drawing,
                           lambda doc: extract_design(fakes.fake_app(), design))


def test_base_view_and_sheet_order():
    drawing, sheet, view = fixture()
    drawing.sheets.append(NS(name='Portrait', width=21, height=29.7,
                             drawingViews=[], drawingDimensions=[]))
    model = extract(drawing)
    validate(model)
    d = model['drawing']
    assert d['refusals'] == []
    assert d['source_model'] == 'current'
    assert [s['name'] for s in d['sheets']] == ['Main', 'Portrait']
    assert d['sheets'][0]['width_mm'] == 420
    assert d['sheets'][1]['height_mm'] == 297
    assert d['sheets'][0]['views'][0] == dict(name='Front', kind='base',
        source_model='current', orientation='front', scale='0.5:1', position_mm=[100, 80])
    assert model['timeline']


def test_named_dependent_views_and_dimensions():
    drawing, sheet, view = fixture()
    for kind in ['Projected', 'Section']:
        sheet.drawingViews.append(NS(name=kind, objectType='adsk::drawing::'+kind+'DrawingView'))
    sheet.drawingDimensions.append(NS(name='Width', objectType='adsk::drawing::LinearDimension'))
    model = extract(drawing)
    validate(model)
    reasons = model['drawing']['refusals']
    assert any('Main/Projected: drawing view projected refused' in r for r in reasons)
    assert any('Main/Section: drawing view section refused' in r for r in reasons)
    assert any('Main/Width: drawing dimension LinearDimension refused' in r for r in reasons)


def test_unresolved_and_mixed_references():
    drawing, sheet, view = fixture()
    sheet.drawingViews.append(NS(**{**vars(view), 'name': 'Other', 'referencedDocument': NS(name='Other')}))
    assert any('Main/Other' in r and 'mismatch' in r for r in extract(drawing)['drawing']['refusals'])
    view.referencedDocument = None
    assert any('Main/Front' in r and 'missing referenced' in r for r in extract(drawing)['drawing']['refusals'])


def test_invalid_geometry_and_projection_are_refused():
    for field, value in [('scale', 0), ('scale', float('nan')),
                         ('position', pt(float('inf'), 0)), ('orientation', 'Custom')]:
        drawing, sheet, view = fixture()
        setattr(view, field, value)
        assert any('Main/Front' in r for r in extract(drawing)['drawing']['refusals'])
    drawing, sheet, view = fixture()
    drawing.projectionAngle = 'unknown'
    sheet.width = -1
    reasons = extract(drawing)['drawing']['refusals']
    assert any('projection' in r for r in reasons)
    assert any('Main: invalid drawing paper' in r for r in reasons)
