"""Faces that have an appearance of their own."""

import json
import os
import zipfile

import pytest

import fakes
from extract import appearance, extract_design, screen_colors
from extract.bodies import apply_looks, extract_bodies, placed_looks
from extract.common import Context
from fakes import NS, pt
from test_extract import box_design, validate


def notes(*looks):
    design, _ = box_design()
    design.allComponents[0].bRepBodies[0].faces = [NS(appearance=NS(name=name)) for name in looks]
    return extract_design(fakes.fake_app(), design)["warnings"]


def test_a_body_with_differently_colored_faces_is_named():
    assert notes("Steel", "Steel", "Paint - Red") == [
        "Info: Body1: some of its faces have an appearance of their own; a body rebuilt from its steps gets one color"]


def test_faces_that_look_alike_get_no_note():
    assert notes("Steel", "Steel") == []


# Where Fusion says that an appearance comes from.
BODY, FACE, OVERRIDE = 1, 3, 4


def paint(name, color, transparency=None):
    entries = [NS(id="generic_diffuse", name="Color", value=color and NS(red=color[0], green=color[1], blue=color[2]))]
    if transparency is not None:
        entries.append(NS(id="generic_transparency", value=transparency))
    return NS(id=name, name=name, appearanceProperties=entries)


DARK = paint("Dark", (40, 40, 40))
WHITE = paint("White", (250, 250, 250))
RED = paint("Red", (200, 0, 0))
GLASS = paint("Glass", (10, 20, 30), transparency=0.7)


def face(look=DARK, source=BODY, at=(0.0, 0.0, 0.0), on=True):
    """A face whose point is `at`, in cm. `on` is what its evaluator says about that point."""
    evaluator = NS(getParameterAtPoint=lambda point: (True, point), isParameterOnFace=lambda _: on)
    return NS(appearance=look, appearanceSourceType=source, pointOnFace=pt(*at), evaluator=evaluator)


def painted(*faces):
    """The body row and the warnings of the box with the body dark and these faces."""
    design, _ = box_design()
    body = design.allComponents[0].bRepBodies[0]
    body.appearance, body.faces = DARK, list(faces)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["bodies"][0], model["warnings"]


def test_a_white_face_of_a_dark_box_is_listed():
    row, notes = painted(face(), face(WHITE, OVERRIDE, at=(2.0, 1.5, 1.0)), face())
    assert row["color"] == [40, 40, 40]
    assert row["face_colors"] == [{"color": [250, 250, 250], "points_mm": [[20.0, 15.0, 10.0]]}]
    assert notes == []


def test_two_looks_on_five_faces():
    row, notes = painted(face(WHITE, OVERRIDE, at=(1, 0, 0)), face(RED, FACE, at=(2, 0, 0)), face(),
                         face(WHITE, OVERRIDE, at=(3, 0, 0)), face(WHITE, OVERRIDE, at=(4, 0, 0)))
    assert row["face_colors"] == [
        {"color": [200, 0, 0], "points_mm": [[20.0, 0.0, 0.0]]},
        {"color": [250, 250, 250], "points_mm": [[10.0, 0.0, 0.0], [30.0, 0.0, 0.0], [40.0, 0.0, 0.0]]}]
    assert notes == []


def test_a_see_through_face_keeps_its_opacity():
    row, _ = painted(face(), face(GLASS, OVERRIDE))
    assert "opacity" not in row
    assert row["face_colors"] == [{"color": [10, 20, 30], "opacity": 0.3, "points_mm": [[0.0, 0.0, 0.0]]}]


def test_an_inherited_look_is_not_listed():
    row, notes = painted(face(), face(WHITE, BODY), face(RED, 0))
    assert "face_colors" not in row and notes == []


def test_an_override_that_looks_like_the_body_is_not_listed():
    row, notes = painted(face(), face(DARK, OVERRIDE))
    assert "face_colors" not in row and notes == []


def test_the_other_faces_are_listed_when_nearly_all_give_the_body_its_color():
    row, notes = painted(*[face(WHITE, OVERRIDE) for _ in range(9)], face(at=(5, 0, 0)))
    assert row["color"] == [250, 250, 250]
    assert row["face_colors"] == [{"color": [40, 40, 40], "points_mm": [[50.0, 0.0, 0.0]]}]
    assert notes == []


@pytest.mark.parametrize("unproven", [face(WHITE, OVERRIDE, on=False), face(WHITE, OVERRIDE, on=None)])
def test_a_point_that_cannot_be_checked_is_named(unproven):
    row, notes = painted(face(), face(), unproven)
    assert "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 1 face with an appearance of their own are not exported: "
                     "no point could be checked to lie on the face"]


def test_a_face_color_that_cannot_be_told_is_named():
    row, notes = painted(face(), face(), face(paint("Wood", None), OVERRIDE))
    assert "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 1 face with an appearance of their own are not exported: "
                     "their color can't be told"]


def test_a_textured_black_face_keeps_the_body_color():
    textured = paint("Grain", (0, 0, 0))
    textured.appearanceProperties[0].connectedTexture = NS()
    row, notes = painted(face(), face(), face(textured, OVERRIDE))
    assert row["color"] == [40, 40, 40] and "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 1 face with an appearance of their own are not exported: "
                     "their color comes from a texture; its picture isn't exported"]


def test_textured_black_on_every_face_does_not_hide_the_body_color():
    textured = paint("Grain", (0, 0, 0))
    textured.appearanceProperties[0].hasConnectedTexture = True
    row, notes = painted(*[face(textured, OVERRIDE) for _ in range(6)])
    assert row["color"] == [40, 40, 40] and "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 6 faces with an appearance of their own are not exported: "
                     "their color comes from a texture; its picture isn't exported"]


def test_a_textured_face_with_a_base_color_keeps_it():
    textured = paint("Printed", (5, 6, 7))
    textured.appearanceProperties[0].connectedTexture = NS()
    row, notes = painted(face(), face(), face(textured, OVERRIDE))
    assert row["face_colors"] == [{"color": [5, 6, 7], "points_mm": [[0.0, 0.0, 0.0]]}]
    assert notes == []


def test_a_plain_black_face_keeps_its_color():
    row, notes = painted(face(), face(), face(paint("Plain black", (0, 0, 0)), OVERRIDE))
    assert row["face_colors"] == [{"color": [0, 0, 0], "points_mm": [[0.0, 0.0, 0.0]]}]
    assert notes == []


def test_the_faces_of_one_body_are_limited(monkeypatch):
    monkeypatch.setattr(appearance, "MAX_FACE_COLORS", 3)
    row, notes = painted(*[face() for _ in range(8)], *[face(WHITE, OVERRIDE) for _ in range(4)],
                         face(RED, OVERRIDE))
    assert [(entry["color"], len(entry["points_mm"])) for entry in row["face_colors"]] == [
        ([200, 0, 0], 1), ([250, 250, 250], 2)]
    assert len(notes) == 1 and notes[0].startswith("Info: Body1: only ") and "2 more" in notes[0]


def test_a_look_of_the_assembly_replaces_the_listed_faces():
    listed = [{"color": [1, 2, 3], "points_mm": [[0, 0, 0]]}]
    newer = [{"color": [4, 5, 6], "points_mm": [[0, 0, 0]]}]
    row = {"name": "Body1", "color": [40, 40, 40], "face_colors": listed}
    apply_looks([row], {"Body1": (1.0, (40, 40, 40), newer)})
    assert row["face_colors"] == listed
    apply_looks([row], {"Body1": (1.0, (200, 0, 0), newer)})
    assert row["face_colors"] == newer
    apply_looks([row], {"Body1": (1.0, (40, 40, 40), [])})
    assert "face_colors" not in row
    shape = {"name": "Body1", "step_text": "x"}
    apply_looks([shape], {"Body1": (1.0, (200, 0, 0), newer)})
    assert "face_colors" not in shape


def exported(faces, shown=DARK, **attrs):
    """The whole model of the box with the body showing `shown` and these faces, as text."""
    design, _ = box_design()
    body = design.allComponents[0].bRepBodies[0]
    body.appearance, body.faces = shown, faces
    vars(body).update(attrs)
    return json.dumps(extract_design(fakes.fake_app(), design), sort_keys=True)


@pytest.mark.parametrize("faces, shown", [
    ([face() for _ in range(6)], DARK),                        # every face inherits
    ([face(DARK, OVERRIDE) for _ in range(6)], DARK),          # every face set to the body's look
    ([face(WHITE, OVERRIDE) for _ in range(6)], DARK),         # every face painted the same
    ([face(), face(DARK, FACE), face(DARK, OVERRIDE)], DARK),  # both
    ([face(paint("Wood", None), OVERRIDE) for _ in range(6)], DARK),
    ([face(GLASS, OVERRIDE) for _ in range(6)], GLASS),
])
def test_a_body_of_one_color_is_exported_as_before(faces, shown):
    # Faces that don't say where their appearance comes from are read as before single faces had
    # colors of their own, so the two models must be the same.
    before = [NS(appearance=each.appearance) for each in faces]
    now = exported(faces, shown)
    assert now == exported(before, shown)
    assert "face_colors" not in now


def test_listed_faces_take_the_opacity_that_a_placement_gives_the_body():
    faces = [face(DARK, OVERRIDE), face(RED, OVERRIDE), face()]
    design, _ = box_design()
    component = design.allComponents[0]
    body = component.bRepBodies[0]
    body.appearance, body.faces = DARK, faces
    body.createForAssemblyContext = lambda _: NS(appearance=DARK, faces=faces, opacity=0.5)
    component.parentDesign = NS(rootComponent=NS(allOccurrencesByComponent=lambda _: [NS(appearance=None)]))
    row = extract_design(fakes.fake_app(), design)["bodies"][0]
    assert row["opacity"] == 0.5
    assert row["face_colors"] == [{"color": [200, 0, 0], "opacity": 0.5, "points_mm": [[0.0, 0.0, 0.0]]}]


def over_a_painted_component(faces):
    """The body row of a box of steel in a red component, with these faces."""
    design, _ = box_design()
    component = design.allComponents[0]
    component.appearance = RED
    body = component.bRepBodies[0]
    body.material, body.appearance, body.faces = NS(appearance=DARK), DARK, faces
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["bodies"][0]


@pytest.mark.parametrize("source", [FACE, OVERRIDE])
def test_one_look_on_every_face_is_the_color_of_the_body(source):
    # The faces show the look of the material again, which covers the paint of the component.
    row = over_a_painted_component([face(DARK, source) for _ in range(6)])
    assert row["color"] == [40, 40, 40] and "face_colors" not in row


def test_a_see_through_look_on_every_face_makes_the_body_see_through():
    row = over_a_painted_component([face(GLASS, OVERRIDE) for _ in range(6)])
    assert row["color"] == [10, 20, 30] and row["opacity"] == 0.3 and "face_colors" not in row


def test_the_look_the_body_has_anyway_on_every_face_changes_nothing():
    faces = [face(DARK, OVERRIDE) for _ in range(6)]
    assert exported(faces) == exported([face() for _ in range(6)])


@pytest.mark.parametrize("painted_faces, color, listed", [
    (9, [250, 250, 250], [40, 40, 40]),  # nearly all: the body gets their color
    (5, [40, 40, 40], [250, 250, 250]),  # fewer: the body keeps its own
])
def test_all_faces_but_one_share_a_look(painted_faces, color, listed):
    row, notes = painted(*[face(WHITE, OVERRIDE) for _ in range(painted_faces)], face())
    assert row["color"] == color and notes == []
    [entry] = row["face_colors"]
    assert entry["color"] == listed
    assert len(entry["points_mm"]) == (1 if color == [250, 250, 250] else painted_faces)


def test_all_faces_but_one_in_the_look_of_the_material_are_listed():
    row = over_a_painted_component([face(DARK, OVERRIDE) for _ in range(9)] + [face(RED, BODY)])
    assert row["color"] == [200, 0, 0]
    [entry] = row["face_colors"]
    assert entry["color"] == [40, 40, 40] and len(entry["points_mm"]) == 9


def test_copies_of_one_library_appearance_keep_their_own_colors():
    # Fusion keeps the ID of a library appearance in every copy of it.
    copies = [paint("Paint (1)", (255, 128, 64)), paint("Paint (2)", (48, 59, 150), transparency=0.7)]
    for look in copies:
        look.id = "Prism-001"
    colors, opacities = {}, {}
    assert [appearance._appearance_color(look, colors) for look in copies] == [(255, 128, 64), (48, 59, 150)]
    assert [appearance._appearance_opacity(look, opacities) for look in copies] == [1.0, pytest.approx(0.3)]


# Bodies whose appearance shares its ID with others, so that their colors come from a 3MF file.
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
STEEL = paint("Steel", (160, 160, 160))
# The two triangles of each side, by the numbers of the box's corners.
SIDES = [(0, 1, 3), (0, 3, 2), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
         (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 3, 7), (1, 7, 5)]


def lit(base, glow, level, on=True):
    color = lambda c: NS(red=c[0], green=c[1], blue=c[2])
    return NS(id="Lit", name="Lit", appearanceProperties=[
        NS(id="opaque_albedo", name="Color", value=color(base)), NS(id="opaque_emission", value=on),
        NS(id="opaque_luminance", value=level), NS(id="opaque_luminance_modifier", value=color(glow))])


def test_a_lit_display_gets_the_color_of_its_light():
    # The white display of a printer whose base color is nearly black.
    color = appearance._appearance_color(lit((25, 25, 25), (141, 144, 147), 1100.0), {})
    assert min(color) >= 250
    # A red box that glows green is olive at a low level and green at a high one, as Fusion shows it.
    dim, bright = (appearance._appearance_color(lit((180, 30, 30), (30, 180, 30), level), {})
                   for level in (200.0, 3000.0))
    assert dim[0] > dim[1] > 100 > dim[2]
    assert bright[1] == 255 > bright[0]


@pytest.mark.parametrize("look", [
    lit((25, 25, 25), (141, 144, 147), 1100.0, on=False),
    lit((25, 25, 25), (141, 144, 147), 0.0),
    lit((25, 25, 25), (141, 144, 147), None),
    lit((25, 25, 25), (0, 0, 0), 1100.0),
])
def test_an_unlit_look_keeps_its_base_color(look):
    assert appearance._appearance_color(look, {}) == (25, 25, 25)


@pytest.mark.parametrize('glow', [(0, 0, 0), (30, 180, 30)])
def test_a_textured_glow_only_uses_a_nonblack_base_color(glow):
    look = lit((180, 30, 30), glow, 200.0)
    expected = appearance._appearance_color(look, {})
    look.appearanceProperties[-1].connectedTexture = NS()
    assert appearance._appearance_color(look, {}) == expected
    if glow == (0, 0, 0):
        assert appearance._property_color(look.appearanceProperties[-1]) is None


def test_a_glow_does_not_supply_a_missing_base_color():
    look = lit((0, 0, 0), (30, 180, 30), 200.0)
    look.appearanceProperties[0].connectedTexture = NS()
    assert appearance._base_and_shown(look) == (None, None)


def corners(size, at=(0, 0, 0)):
    return [tuple(at[i] + size[i] * bit[i] for i in range(3))
            for bit in ((x, y, z) for z in (0, 1) for y in (0, 1) for x in (0, 1))]


def mesh(points, colors, sides=()):
    """An object of a 3MF file: its corners in mm, its colors, and the color number of some triangles."""
    return points, colors, dict(sides)


def write_3mf(path, *objects, unit="millimeter", item=""):
    text = [f'<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="{unit}" '
            'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"><resources>']
    for number, (points, colors, sides) in enumerate(objects, 1):
        text += [f'<m:colorgroup id="{2 * number}">', *(f'<m:color color="{color}"/>' for color in colors),
                 f'</m:colorgroup><object id="{2 * number + 1}" name="Body1" pid="{2 * number}" pindex="0"><mesh><vertices>',
                 *('<vertex x="%s" y="%s" z="%s"/>' % point for point in points), '</vertices><triangles>']
        for index, side in enumerate(SIDES):
            own = f' pid="{2 * number}" p1="{sides[index]}"' if index in sides else ""
            text.append('<triangle v1="%s" v2="%s" v3="%s"' % side + own + '/>')
        text.append('</triangles></mesh></object>')
    text += ['</resources><build>', *(f'<item objectid="{2 * n + 1}"{item}/>' for n in range(1, len(objects) + 1)),
             '</build></model>']
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("3D/3dmodel.model", "".join(text))


class Writer:
    """An export manager that writes the same objects each time, and keeps what it was asked for."""

    def __init__(self, *objects, **how):
        self.objects, self.how, self.asked = objects, how, []

    def createC3MFExportOptions(self, geometry, path):
        self.asked.append(NS(geometry=geometry, path=path, sendToPrintUtility=True))
        return self.asked[-1]

    def execute(self, options):
        write_3mf(options.path, *self.objects, **self.how)
        return True


def shaped(size, look, *faces, name="Body1"):
    """A steel body with the shape of a box, `size` in mm, that Fusion's API says has `look`."""
    body = fakes.fake_body(name, 1.0, 6.0, [v / 20 for v in size])
    body.material, body.appearance, body.faces = NS(appearance=STEEL), look, list(faces)
    body.vertices = [NS(geometry=pt(*(v / 10 for v in point))) for point in corners(size)]
    body.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(*(v / 10 for v in size)))
    body.createForAssemblyContext = lambda _: NS(appearance=look, faces=body.faces)
    return body


def opaque(color):
    look = paint("Opaque(%d,%d,%d)" % color, color)
    look.id = "PrismOpaque"
    return look


ORANGE, BLUE = opaque((249, 103, 20)), opaque((48, 59, 150))
BLACK_3MF, WHITE_3MF = "#191919FF", "#FAFAFAFF"
SIZE = (20, 30, 10)


def alone(body, writer, looks=(ORANGE, BLUE)):
    """The body row and the warnings of a design with nothing but the body."""
    design, _ = box_design()
    component = design.allComponents[0]
    component.bRepBodies = [body]
    design.appearances, design.exportManager, design.rootComponent = list(looks), writer, component
    component.parentDesign = design
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["bodies"][0], [note for note in model["warnings"] if "color" in note]


def test_a_shared_id_takes_the_color_on_screen():
    writer = Writer(mesh(corners((5, 5, 5)), [WHITE_3MF]), mesh(corners(SIZE), [BLACK_3MF]))
    row, notes = alone(shaped(SIZE, ORANGE), writer)
    assert row["color"] == [25, 25, 25] and "face_colors" not in row and notes == []
    assert len(writer.asked) == 1 and writer.asked[0].sendToPrintUtility is False
    assert not os.path.exists(os.path.dirname(writer.asked[0].path))


@pytest.mark.parametrize("looks", [(), (ORANGE,), (ORANGE, STEEL), (ORANGE, STEEL, STEEL)])
def test_no_file_is_written_when_the_id_of_the_body_is_its_own(looks):
    writer = Writer()
    row, notes = alone(shaped(SIZE, ORANGE), writer, looks)
    assert row["color"] == [249, 103, 20] and writer.asked == [] and notes == []


def test_the_faces_get_their_colors_on_screen():
    top = face(BLUE, OVERRIDE, at=(1.0, 1.0, 1.0))
    others = [face(BLUE, at=at) for at in ((1, 1, 0), (1, 0, .5), (1, 3, .5), (0, 1, .5), (2, 1, .5))]
    writer = Writer(mesh(corners(SIZE), [BLACK_3MF, WHITE_3MF], {2: 1, 3: 1}))
    row, notes = alone(shaped(SIZE, ORANGE, top, *others), writer)
    assert row["color"] == [25, 25, 25] and notes == []
    assert row["face_colors"] == [{"color": [250, 250, 250], "points_mm": [[10.0, 10.0, 10.0]]}]


DISPLAY = lit((25, 25, 25), (141, 144, 147), 1100.0)


@pytest.mark.parametrize("sides", [{}, {2: 1, 3: 1}])
def test_a_lit_face_gets_its_light_that_the_file_leaves_out(sides):
    # The file has a black body, or one whose top is black. Only the API knows that the top is lit.
    top = face(DISPLAY, OVERRIDE, at=(1.0, 1.0, 1.0))
    others = [face(BLUE, at=at) for at in ((1, 1, 0), (1, 0, .5), (1, 3, .5), (0, 1, .5), (2, 1, .5))]
    colors = [WHITE_3MF, BLACK_3MF] if sides else [BLACK_3MF]
    row, notes = alone(shaped(SIZE, ORANGE, top, *others), Writer(mesh(corners(SIZE), colors, sides)),
                       (ORANGE, BLUE, DISPLAY))
    assert row["color"] == ([250, 250, 250] if sides else [25, 25, 25]) and notes == []
    (entry,) = row["face_colors"]
    assert min(entry["color"]) >= 250 and entry["points_mm"] == [[10.0, 10.0, 10.0]]


@pytest.mark.parametrize("shown, looks", [
    (WHITE_3MF, (ORANGE, BLUE, DISPLAY)),  # the file has another color there than this appearance
    (BLACK_3MF, (ORANGE, BLUE, DISPLAY, lit((90, 0, 0), (0, 90, 0), 500.0))),  # its ID isn't its own
])
def test_a_light_that_is_not_certain_is_left_out(shown, looks):
    body = shaped(SIZE, ORANGE, face(DISPLAY, OVERRIDE, at=(1.0, 1.0, 1.0)), face(BLUE, at=(1, 1, 0)))
    row, _ = alone(body, Writer(mesh(corners(SIZE), [shown])), looks)
    assert row["color"] == [25 if shown == BLACK_3MF else 250] * 3 and "face_colors" not in row


def test_a_body_that_is_lit_all_over_has_the_color_of_its_light():
    faces = [face(DISPLAY, at=at) for at in ((1, 1, 0), (1, 1, 1), (1, 0, .5))]
    screw = face(ORANGE, at=(1, 3, .5))
    writer = Writer(mesh(corners(SIZE), [BLACK_3MF, WHITE_3MF], {8: 1, 9: 1}))
    row, _ = alone(shaped(SIZE, ORANGE, *faces, *faces, *faces, *faces, screw), writer, (ORANGE, BLUE, DISPLAY))
    assert min(row["color"]) >= 250


def test_a_lit_body_with_one_color_in_the_file_gets_one_color():
    faces = [face(DISPLAY, at=at) for at in ((1, 1, 0), (1, 1, 1), (1, 0, .5), (1, 3, .5), (0, 1, .5))]
    unproven = face(DISPLAY, at=(2, 1, .5), on=False)
    writer = Writer(mesh(corners(SIZE), [BLACK_3MF]))
    row, notes = alone(shaped(SIZE, ORANGE, *faces), writer, (ORANGE, BLUE, DISPLAY))
    assert min(row["color"]) >= 250 and "face_colors" not in row and notes == []
    # A face without a sure point costs no note: the file has one color for all of them.
    assert alone(shaped(SIZE, ORANGE, *faces, unproven), writer, (ORANGE, BLUE, DISPLAY))[1] == []


def test_a_face_at_the_border_of_two_colors_is_named():
    faces = [face(ORANGE, at=(1, 0, 1)), face(ORANGE, at=(1, 1, 0))]
    writer = Writer(mesh(corners(SIZE), [BLACK_3MF, WHITE_3MF], {2: 1, 3: 1}))
    row, notes = alone(shaped(SIZE, ORANGE, *faces), writer)
    assert row["color"] == [25, 25, 25] and "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 1 face can't be told"]


def test_a_file_in_another_unit():
    points = [tuple(v / 10 for v in point) for point in corners(SIZE)]
    assert alone(shaped(SIZE, ORANGE), Writer(mesh(points, [BLACK_3MF]), unit="centimeter"))[0]["color"] == [25, 25, 25]


def damaged(options):
    with open(options.path, "wb") as stream:
        stream.write(b"PK no archive")
    return True


def cut_off(options):
    with zipfile.ZipFile(options.path, "w") as archive:
        archive.writestr("3D/3dmodel.model", '<model unit="millimeter"><resources><object id="1"><mesh>')
    return True


def fails(options):
    raise RuntimeError("3 : not now")


@pytest.mark.parametrize("writer, reason", [
    (NS(), "this version of Fusion can't write 3MF files"),
    (NS(execute=damaged), "its file is damaged"),
    (NS(execute=cut_off), "its file is damaged"),
    (NS(execute=lambda options: False), "Fusion couldn't write its file"),
    (NS(execute=fails), "Fusion couldn't write its file: 3 : not now"),
    (Writer(mesh(corners((20, 30, 11)), [BLACK_3MF])), "it isn't in the file from Fusion"),
    (Writer(mesh(corners(SIZE), ["none"])), "its file has no color for it"),
    (Writer(mesh(corners(SIZE), [BLACK_3MF]), item=' transform="1 0 0 0 1 0 0 0 1 5 0 0"'),
     "its file is laid out in an unexpected way"),
    (Writer(mesh(corners(SIZE), [BLACK_3MF]), mesh(corners(SIZE), [WHITE_3MF])),
     "several bodies in the file from Fusion could be it"),
])
def test_without_a_sure_color_the_material_is_used_and_said(writer, reason):
    if not isinstance(writer, Writer) and hasattr(writer, "execute"):
        writer.createC3MFExportOptions = lambda geometry, path: NS(path=path)
    row, notes = alone(shaped(SIZE, ORANGE), writer)
    assert row["color"] == [160, 160, 160]
    assert len(notes) == 1 and notes[0].startswith("Info: ") and notes[0].endswith(f"/Body1 ({reason})")


@pytest.mark.parametrize("limit, reason", [("MAX_BYTES", "its file is too large"),
                                           ("MAX_SECONDS", "getting the colors took too long"),
                                           ("MAX_READ_SECONDS", "getting the colors took too long")])
def test_the_file_is_limited(monkeypatch, limit, reason):
    monkeypatch.setattr(screen_colors, limit, -1)
    row, notes = alone(shaped(SIZE, ORANGE), Writer(mesh(corners(SIZE), [BLACK_3MF])))
    assert row["color"] == [160, 160, 160] and reason in notes[0]


def test_a_file_that_took_fusion_long_is_still_read(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(screen_colors, "time", NS(monotonic=lambda: now[0]))
    writer = Writer(mesh(corners(SIZE), [BLACK_3MF]))
    write = writer.execute

    def slowly(options):
        now[0] += screen_colors.MAX_SECONDS + 1
        return write(options)
    writer.execute = slowly
    row, notes = alone(shaped(SIZE, ORANGE), writer)
    assert row["color"] == [25, 25, 25] and notes == []


def test_a_mesh_without_some_round_corners_still_fits():
    points = corners(SIZE)
    points[7] = (19.8, 30, 10)
    assert alone(shaped(SIZE, ORANGE), Writer(mesh(points, [BLACK_3MF])))[0]["color"] == [25, 25, 25]
    # A smaller body in one end of it has half of its corners too.
    inner = corners((20, 30, 5))
    assert alone(shaped(SIZE, ORANGE), Writer(mesh(inner, [BLACK_3MF])))[0]["color"] == [160, 160, 160]


def placed_part(name, body, path, move, looks, document, around=None):
    """A component of a linked design and its placement, moved by `move` in cm."""
    component = fakes.obj("Component", name=name, bRepBodies=[body])
    component.parentDesign = NS(appearances=looks, parentDocument=NS(name=document), activeOccurrence=None)
    matrix = list(IDENTITY)
    matrix[3], matrix[7], matrix[11] = move
    return component, NS(component=component, fullPathName=path, appearance=None, assemblyContext=around,
                         transform2=NS(asArray=lambda: matrix))


def test_one_file_covers_all_parts_of_a_linked_design():
    looks = [ORANGE, BLUE]
    unit, unit_at = placed_part("Unit", shaped((9, 9, 9), ORANGE), "Unit:1", (7, 0, 0), looks, "Unit")
    one, one_at = placed_part("One", shaped(SIZE, ORANGE), "Unit:1+One:1", (7, 5, 0), looks, "Unit", unit_at)
    two, two_at = placed_part("Two", shaped(SIZE, ORANGE), "Unit:1+Two:1", (7, 0, 5), looks, "Unit", unit_at)
    # The file has the exported placement where its own component has it.
    writer = Writer(mesh(corners(SIZE, (0, 50, 0)), [BLACK_3MF]), mesh(corners(SIZE, (0, 0, 50)), [WHITE_3MF]))
    root = fakes.obj("Component", name="Root", allOccurrences=[unit_at, one_at, two_at])
    screen = screen_colors.ScreenColors(NS(rootComponent=root, exportManager=writer))
    seen = [placed_looks(part, [at], screen) for part, at in ((one, one_at), (two, two_at))]
    assert seen == [({"Body1": (1.0, (25, 25, 25), [], True)}, []), ({"Body1": (1.0, (250, 250, 250), [], True)}, [])]
    assert [each.geometry for each in writer.asked] == [unit_at] and screen.notes() == []


def test_an_opened_linked_design_gets_the_colors_of_the_assembly():
    # It writes no file of its own, and doesn't keep a color that can be another body's.
    body = shaped(SIZE, ORANGE, face(BLUE, OVERRIDE), face(ORANGE))
    component, _ = placed_part("One", body, "One:1", (0, 0, 0), [ORANGE, BLUE], "Unit")
    screen, context = screen_colors.ScreenColors(), Context()
    row = extract_bodies(NS(allComponents=[component], screen=screen), context)[0]
    assert row["color"] == [160, 160, 160] and "face_colors" not in row
    assert context.warnings == [] and screen.notes() == []
    listed = [{"color": [4, 5, 6], "points_mm": [[0, 0, 0]]}]
    apply_looks([row], {"Body1": (1.0, (160, 160, 160), listed, True)})
    assert row["face_colors"] == listed


def test_the_note_lists_a_few_of_many_bodies():
    screen = screen_colors.ScreenColors(NS(rootComponent=None))
    screen._failed = {"why": [f"Part/Body{i}" for i in range(1200)]}
    note, = screen.notes()
    assert "Part/Body9, and 1,190 more (why)" in note and "Body10" not in note


def owned(document, color, transparency=None):
    """An appearance that a design has under the ID and name that other designs use too."""
    look = paint("Paint", color, transparency)
    look.parent = NS(parentDocument=NS(name=document, dataFile=NS(id=document)))
    return look


def linked_component(document, look, faces=0):
    """A component of its own linked design, with a body in that design's appearance."""
    body = fakes.fake_body("Body1", 1, 6, (0, 0, 0))
    body.appearance, body.faces = look, [NS(appearance=look) for _ in range(faces)]
    component = fakes.obj("Component", name=document, token="same", bRepBodies=[body])
    fakes.component_document([component], document)
    return component


@pytest.mark.parametrize("faces", [0, 61])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_designs_with_the_same_appearance_name_keep_their_own_looks(order, faces):
    components = [linked_component("first", owned("first", (0, 0, 192)), faces),
                  linked_component("second", owned("second", (219, 219, 219), 0.7), faces)]
    rows = extract_bodies(NS(allComponents=[components[i] for i in order]), Context())
    shown = {i: (row["color"], row.get("opacity", 1)) for i, row in zip(order, rows)}
    assert shown == {0: ([0, 0, 192], 1), 1: ([219, 219, 219], pytest.approx(0.3))}


@pytest.mark.parametrize("has_parent", [True, False])
@pytest.mark.parametrize("faces", [0, 61])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_an_override_of_the_assembly_is_kept_apart_from_the_parts_own_look(order, faces, has_parent):
    own, over = owned("part", (0, 0, 192)), owned("assembly", (219, 219, 219), 0.7)
    if not has_parent:
        del own.parent, over.parent
    component = linked_component("part", own, faces)
    first, second = component.bRepBodies[0], fakes.fake_body("Body2", 1, 6, (0, 0, 0))
    second.appearance, second.faces = own, first.faces
    component.bRepBodies.append(second)
    plain, painted_over = NS(appearance=None, assemblyContext=None), NS(appearance=over, assemblyContext=None)
    for body in component.bRepBodies:
        body.createForAssemblyContext = lambda each: NS(
            appearance=each.appearance or own, faces=[NS(appearance=each.appearance or own)] * faces)
    placements = [[plain, painted_over][i] for i in order]
    opacities, colors = {}, {}
    for body in component.bRepBodies:
        # Both placements at once: two colors, and the part's own opacity as they differ in it.
        opacity, color, differs = appearance.body_look(body, component, opacities, colors, placements)
        assert (opacity, color, differs) == (1, [(0, 0, 192), (219, 219, 219)][order[0]], True)
        # One at a time, with what the others left in the caches.
        for i in order:
            look = appearance.body_look(body, component, opacities, colors, [[plain, painted_over][i]])
            assert look == [(1, (0, 0, 192), False), (pytest.approx(0.3), (219, 219, 219), False)][i]


def test_an_override_named_like_the_material_still_covers_it():
    own, over = owned("part", (0, 0, 192)), owned("assembly", (219, 219, 219))
    component = linked_component("part", own)
    body = component.bRepBodies[0]
    body.material = NS(appearance=own)
    body.createForAssemblyContext = lambda _: NS(appearance=own, faces=[])
    placement = NS(appearance=over, assemblyContext=None)
    assert appearance.body_look(body, component, {}, {}, [placement])[1] == (219, 219, 219)


def test_the_caches_hold_only_plain_values():
    own, over = owned("part", (0, 0, 192)), owned("assembly", (219, 219, 219), 0.7)
    component = linked_component("part", own)
    body = component.bRepBodies[0]
    body.createForAssemblyContext = lambda each: NS(appearance=each.appearance, faces=[])
    opacities, colors = {}, {}
    appearance.body_look(body, component, opacities, colors, [NS(appearance=over, assemblyContext=None)])

    def plain(value):
        if isinstance(value, dict):
            return all(plain(pair) for pair in value.items())
        return all(map(plain, value)) if isinstance(value, tuple) else isinstance(value, (str, int, float, type(None)))
    assert colors and opacities and all(plain(pair) for cache in (opacities, colors) for pair in cache.items())


def test_an_overridden_appearance_is_read_once_for_many_bodies_and_placements():
    reads = []

    class Counted(NS):
        @property
        def appearanceProperties(self):
            reads.append(self.name)
            return paint("Paint", (219, 219, 219)).appearanceProperties

    over = Counted(id="Paint", name="Paint", parent=owned("assembly", (0, 0, 0)).parent)
    component = linked_component("part", owned("part", (0, 0, 192)))
    body = component.bRepBodies[0]
    body.createForAssemblyContext = lambda each: NS(appearance=over, faces=[NS(appearance=over)] * 61)
    opacities, colors = {}, {}
    for _ in range(50):
        appearance.body_look(body, component, opacities, colors, [NS(appearance=over, assemblyContext=None)] * 200)
    assert len(reads) == 2  # once for the color, once for the opacity


def test_a_look_is_given_only_to_the_body_it_belongs_to():
    looks = {"Body1": (1.0, None, [])}
    mesh = {"name": "Body1", "kind": "mesh", "opacity": 0.5}
    other = {"name": "Body2", "opacity": 0.5}
    row = {"name": "Body1", "opacity": 0.5, "color": [1, 2, 3], "face_colors": [{"color": [4, 5, 6]}]}
    apply_looks([mesh, other, row], looks)
    assert mesh == {"name": "Body1", "kind": "mesh", "opacity": 0.5} and other == {"name": "Body2", "opacity": 0.5}
    # Opaque now, and with no color stated the one it has stays.
    assert row == {"name": "Body1", "color": [1, 2, 3]}


def test_a_body_whose_look_cannot_be_read_keeps_what_its_own_design_gave():
    class Nameless:
        isSolid = True

        @property
        def name(self):
            raise RuntimeError("3 : object is invalid")
    component = NS(bRepBodies=[NS(name="Body1"), Nameless(), NS(name="Sheet1", isSolid=False)])
    looks, uneven = placed_looks(component, None, screen_colors.ScreenColors())
    assert list(looks) == ["Body1"] and uneven == []


# The appearance rules on their own, without an export around them.
GRAY_STEEL = paint("Steel", (90, 90, 90))


def copy(override=None, view=None, around=None):
    """A placement with an override of its own, one on the assembly around it, or a look its body shows there."""
    return NS(appearance=override, view=view, assemblyContext=around and NS(appearance=around, assemblyContext=None))


def steel_body(look=None):
    return NS(appearance=look, faces=[], material=NS(appearance=GRAY_STEEL),
              createForAssemblyContext=lambda placement: NS(appearance=placement.view, faces=[]))


def look_of(body, *placements, component=None):
    """(opacity, color, whether the placements differ) of a body as these placements show it."""
    component = component or NS(appearance=None, parentDesign=None)
    return appearance.body_look(body, component, {}, {}, placements=list(placements))


@pytest.mark.parametrize("placement, component, body, color", [
    (copy(override=RED, view=WHITE, around=DARK), DARK, DARK, (250, 250, 250)),
    (copy(override=RED, around=WHITE), DARK, DARK, (200, 0, 0)),
    (copy(around=WHITE), DARK, DARK, (250, 250, 250)),
    (copy(), DARK, WHITE, (40, 40, 40)),
    (copy(), None, WHITE, (250, 250, 250)),
    (copy(), None, None, (90, 90, 90)),
    # The look of the material again overrides nothing, so the next one is asked.
    (copy(override=GRAY_STEEL), None, RED, (200, 0, 0)),
])
def test_where_the_color_of_a_body_comes_from(placement, component, body, color):
    owner = NS(appearance=component, parentDesign=None)
    assert look_of(steel_body(body), placement, component=owner) == (1.0, color, False)


def test_the_most_frequent_color_of_the_copies_is_used_and_said():
    assert look_of(steel_body(), copy(RED), copy(WHITE), copy(WHITE)) == (1.0, (250, 250, 250), True)


def test_a_ninth_copy_in_another_color_is_said():
    assert look_of(steel_body(), *[copy(RED)] * 8, copy(WHITE)) == (1.0, (200, 0, 0), True)
    # All of them are counted, not only the ones that are read.
    assert look_of(steel_body(), *[copy(RED)] * 8, *[copy(WHITE)] * 9) == (1.0, (250, 250, 250), True)


def test_many_copies_that_look_alike_are_not_all_read():
    body, reads = steel_body(), []
    made = body.createForAssemblyContext
    body.createForAssemblyContext = lambda placement: reads.append(placement) or made(placement)
    assert look_of(body, *[copy(RED) for _ in range(300)]) == (1.0, (200, 0, 0), False)
    assert len(reads) == 8


def test_copies_that_differ_in_see_through_keep_that_of_the_part():
    assert look_of(steel_body(), copy(view=RED), copy(view=GLASS))[0] == 1.0
    assert look_of(steel_body(GLASS), copy(view=GLASS), copy(view=GLASS))[0] == 0.3


@pytest.mark.parametrize("entries, opacity", [
    ([], 1.0),
    ([NS(id="generic_transparency", value=0.25)], 0.75),
    ([NS(id="generic_transparency", value=0.0)], 1.0),
    ([NS(id="generic_transparency", value=1.5)], 1.0),   # no share of the light
    ([NS(id="generic_transparency", value=True)], 1.0),  # a switch, not a share
    ([NS(id="glazing_transmittance_color", value=None)], 0.3),
    ([NS(id="glazing_reflectance", value=None), NS(id="generic_transparency", value=0.25)], 0.75),
])
def test_how_see_through_a_material_is(entries, opacity):
    assert appearance._appearance_opacity(NS(id="a", name="A", appearanceProperties=entries), {}) == opacity


def shade(red, green, blue):
    return NS(red=red, green=green, blue=blue)


@pytest.mark.parametrize("entries, color", [
    ([], None),
    # The known property wins over another color, wherever it stands.
    ([NS(id="tint", name="Color", value=shade(1, 2, 3)), NS(id="metal_f0", value=shade(4, 5, 6))], (4, 5, 6)),
    ([NS(id="other", name="Color", value=shade(1, 2, 3)), NS(id="more", name="Edge", value=shade(4, 5, 6))], (1, 2, 3)),
    # Two colors and no name for either: none is guessed.
    ([NS(id="one", name="A", value=shade(1, 2, 3)), NS(id="two", name="B", value=shade(4, 5, 6))], None),
    ([NS(id="opaque_albedo", value=None, values=[shade(1, 2, 3), shade(1, 2, 3)])], (1, 2, 3)),
    ([NS(id="opaque_albedo", value=shade(1, 2, 3), values=[shade(1, 2, 3), shade(4, 5, 6)])], None),
    ([NS(id="opaque_albedo", value=shade(1, 2, 300))], None),
    ([NS(id="opaque_albedo", value=shade(.1, .2, .3))], None),
])
def test_the_base_color_of_an_appearance(entries, color):
    assert appearance._appearance_color(NS(id="a", name="A", appearanceProperties=entries), {}) == color


@pytest.mark.parametrize("readable", [True, False])
def test_placement_picture_notes_are_kept_until_the_assembly_collects_them(tmp_path, readable):
    from test_picture_color import png, texture, write
    path = tmp_path / "picture"
    if readable:
        write(tmp_path, png(1, 1, 2, b"\0\x14\x28\x50"))
    body = NS(name="Panel", appearance=texture(path), material=None, faces=[])
    component = NS(bRepBodies=[body])
    screen = screen_colors.ScreenColors()
    for _ in range(2):
        looks, uneven = placed_looks(component, None, screen)
        assert looks["Panel"][1] == ((20, 40, 80) if readable else (176, 176, 176))
        assert uneven == []
    assert screen.notes() == (["Info: Panel: the picture isn't exported; the body has its average color"] if readable else
                              ["Info: Panel: the picture can't be read; the body has plain gray (176, 176, 176)"])
    assert screen.notes() == []



def test_linked_parts_share_picture_reads_without_sharing_screen_files(tmp_path, monkeypatch):
    from extract import picture_color
    from test_picture_color import texture
    calls = []

    def read(path):
        calls.append(path)
        return (20, 40, 80)

    monkeypatch.setattr(picture_color, "average_color", read)
    body = NS(name="Panel", appearance=texture(tmp_path / "picture"), material=None, faces=[])
    component = NS(bRepBodies=[body])
    assembly = screen_colors.ScreenColors()
    linked = screen_colors.ScreenColors(picture_colors=assembly.picture_colors)
    for screen in (assembly, linked):
        looks, _ = placed_looks(component, None, screen)
        assert looks["Panel"][1] == (20, 40, 80)
    assert len(calls) == 1
    assert assembly._files is not linked._files
