"""What a step names in another component: an axis, a direction, a plane, or a point.

The step stands in component Base, at the top. Component Other holds what the step names, a quarter
turned about Z and moved by (50, 20, 0) mm, so a reference that is read in its own space comes out
in the wrong place. Fusion hands such a reference over as a proxy of an occurrence.
"""

import math

import pytest

import fakes
from extract import extract_design, features, places, stray
from extract.common import component_key
from fakes import NS, obj, pt
from test_extract import (_Occurrence, _boxed, _leaning, _moved_by, _named_component, _wall, box_design,
                          flat_face_at, path_pattern_feature, validate)
from test_surfaces import cut_wall

TURNED = [[0, -1, 0, 5], [1, 0, 0, 2], [0, 0, 1, 0]]  # lengths in cm


class Beside:
    """The box's sketch and extrude in component Base, one more step there, and component Other."""

    def __init__(self, rows=TURNED):
        self.base, self.other = _named_component("Base"), _named_component("Other")
        self.root = NS(name="Root", entityToken="component-root", bRepBodies=[])
        fakes.component_document([self.root, self.base, self.other]).rootComponent = self.root
        self.rows, self.stands = rows, _moved_by()
        self.there = NS(name="Other:1")

    def proxy(self, entity):
        """The entity as a step of another component gets it."""
        return NS(objectType=entity.objectType, assemblyContext=self.there, nativeObject=entity,
                  name=getattr(entity, "name", "reference"))

    def axis(self, origin=(0, 0, 0), direction=(1, 0, 0)):
        return self.proxy(obj("ConstructionAxis", component=self.other,
                              geometry=obj("InfiniteLine3D", origin=pt(*origin), direction=pt(*direction))))

    def plane(self, origin=(1, 0, 0), normal=(1, 0, 0)):
        return self.proxy(obj("ConstructionPlane", component=self.other,
                              geometry=obj("Plane", origin=pt(*origin), normal=pt(*normal))))

    def sketch(self, **frame):
        sketch = fakes.box_sketch("other")
        sketch.name, sketch.parentComponent, sketch.isLightBulbOn = "Guide", self.other, True
        if frame:
            sketch.transform = fakes.transform(frame["origin"], frame["x"], frame["y"], frame["z"])
        return sketch

    def run(self, feature, name="Step", bodies=None, made=None):
        design, own = box_design([fakes.timeline_object(feature, name)])
        self.design = design
        for index in (0, 1):
            design.timeline.item(index).entity.parentComponent = self.base
        feature.parentComponent = self.base
        if made:
            design.timeline.item(1).entity.bodies = made
        self.base.bRepBodies = design.allComponents[0].bRepBodies if bodies is None else bodies
        design.allComponents = [self.base]
        self.there.component = self.other
        there = _Occurrence(design, "Other:1", self.other, self.rows, 2)
        self.root.allOccurrences = [_Occurrence(design, "Base:1", self.base, self.stands, 2), there]
        model = extract_design(fakes.fake_app(), design)
        return model, model["timeline"][-1]


def kept(model, entry, kind):
    assert entry["kind"] == kind, entry.get("reason", model["warnings"])
    return entry


def refused(model, why):
    warnings = [w for w in model["warnings"] if " skipped: " in w]
    assert any(why in w and "Step" in w for w in warnings), model["warnings"]


def near(*values):
    return pytest.approx(list(values), abs=1e-9)


# Revolve axes.

def revolve(beside, axis):
    feature = obj("RevolveFeature", operation=3, axis=axis, angleOne=fakes.param(2 * math.pi))
    design, own = box_design()
    own.parentComponent = beside.base
    feature.profile = fakes.profile_for(own)
    design.timeline = fakes.Timeline([fakes.timeline_object(own, "Sketch1"), fakes.timeline_object(feature, "Step")])
    feature.parentComponent = beside.base
    beside.base.bRepBodies = []
    design.allComponents = [beside.base]
    beside.there.component = beside.other
    beside.root.allOccurrences = [_Occurrence(design, "Base:1", beside.base, _moved_by(), 1),
                                  _Occurrence(design, "Other:1", beside.other, beside.rows, 1)]
    model = extract_design(fakes.fake_app(), design)
    return model, model["timeline"][-1]


def revolve_axis(beside, kind):
    if kind == "ConstructionAxis":
        return beside.axis()
    if kind == "BRepEdge":
        return beside.proxy(obj("BRepEdge", body=NS(parentComponent=beside.other),
                                geometry=fakes.straight((0, 0, 0), (2, 0, 0))))
    line = obj("SketchLine", parentSketch=beside.sketch(),
               worldGeometry=obj("Line3D", startPoint=pt(0, 0, 0), endPoint=pt(2, 0, 0)))
    return beside.proxy(line)


KINDS = ["ConstructionAxis", "BRepEdge", "SketchLine"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_revolve_axis_of_a_turned_component_is_turned_into_the_part(kind):
    beside = Beside()
    model, entry = revolve(beside, revolve_axis(beside, kind))
    kept(model, entry, "revolve")
    assert entry["axis"]["point"] == near(50, 20, 0)
    assert entry["axis"]["direction"] == near(0, 1, 0)
    line = model["timeline"][0]["lines"][-1]
    assert (line["start"], line["end"]) == (near(50, 20), near(50, 21))
    validate(model)


@pytest.mark.parametrize("kind", KINDS)
def test_a_revolve_axis_of_a_component_in_the_same_place_is_read_as_it_is(kind):
    beside = Beside(_moved_by())
    model, entry = revolve(beside, revolve_axis(beside, kind))
    if kind == "SketchLine":  # its sketch isn't one of this part's, as before
        refused(model, "not in an earlier sketch")
        return
    assert kept(model, entry, "revolve")["axis"]["point"] == near(0, 0, 0)
    assert entry["axis"]["direction"] == near(1, 0, 0)


# A profile that is a model face of the turned component: 10 x 20 mm, square to its X axis.

def face_of_other(beside):
    face = flat_face_at(1, [(1, 0), (2, 0), (2, 2), (1, 2)])
    face.body = NS(parentComponent=beside.other)
    face.centroid = pt(1, 1.5, 1)
    return beside.proxy(face)


def corners(model):
    """The corners of the outline that the step brought, in the part's space."""
    sketch = next(row for row in model["timeline"] if row["id"].endswith("_profile"))
    plane = sketch["plane"]
    return sorted([round(o + a * x + b * y, 6) + 0.0 for o, x, y in
                   zip(plane["origin"], plane["x_dir"], plane["y_dir"])]
                  for a, b in (line["start"] for line in sketch["lines"] if not line["construction"]))


# Its corners (10, 10..20, 0..20) mm, turned a quarter about Z and moved by (50, 20, 0).
THERE = sorted([x, 30, z] for x in (40, 30) for z in (0, 20))


def test_an_extrude_of_a_face_of_a_turned_component_starts_where_it_stands():
    beside = Beside()
    feature = obj("ExtrudeFeature", profile=face_of_other(beside), operation=3, hasTwoExtents=False,
                  extentDefinition=obj("ToEntityExtentDefinition", entity=obj(
                      "ConstructionPlane", component=beside.base,
                      geometry=obj("Plane", origin=pt(0, 5, 0), normal=pt(0, 1, 0)))))
    model, entry = beside.run(feature)
    kept(model, entry, "extrude")
    assert corners(model) == THERE
    assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(20),
                               "direction": "positive"}
    validate(model)


def test_a_revolve_of_a_face_of_a_turned_component_turns_where_it_stands():
    beside = Beside()
    axis = obj("ConstructionAxis", component=beside.base,
               geometry=obj("InfiniteLine3D", origin=pt(3, 3, 0), direction=pt(0, 0, 1)))
    model, entry = beside.run(obj("RevolveFeature", profile=face_of_other(beside), operation=3, axis=axis,
                                  angleOne=fakes.param(math.pi)))
    kept(model, entry, "revolve")
    assert corners(model) == THERE
    assert entry["axis"]["point"] == near(30, 30, 0) and entry["axis"]["direction"] == near(0, 0, 1)
    validate(model)


def test_a_revolve_up_to_a_vertex_of_a_turned_component_ends_where_it_stands():
    beside = Beside()
    own_axis = obj("ConstructionAxis", component=beside.base,
                   geometry=obj("InfiniteLine3D", origin=pt(0, 0, 0), direction=pt(1, 0, 0)))
    vertex = beside.proxy(obj("BRepVertex", body=NS(parentComponent=beside.other), geometry=pt(1, 0, 3)))
    model, entry = _revolve_to(beside, own_axis, obj("ToEntityExtentDefinition", entity=vertex))
    assert kept(model, entry, "revolve")["to_point_mm"] == near(50, 30, 30)


def _revolve_to(beside, axis, definition):
    design, own = box_design()
    own.parentComponent = beside.base
    feature = obj("RevolveFeature", operation=3, axis=axis, extentDefinition=definition,
                  profile=fakes.profile_for(own), parentComponent=beside.base)
    design.timeline = fakes.Timeline([fakes.timeline_object(own, "Sketch1"), fakes.timeline_object(feature, "Step")])
    beside.base.bRepBodies = []
    design.allComponents = [beside.base]
    beside.there.component = beside.other
    beside.root.allOccurrences = [_Occurrence(design, "Base:1", beside.base, _moved_by(), 1),
                                  _Occurrence(design, "Other:1", beside.other, beside.rows, 1)]
    model = extract_design(fakes.fake_app(), design)
    return model, model["timeline"][-1]


# Patterns.

def test_a_circular_pattern_turns_about_the_axis_where_it_stands():
    beside = Beside()
    model, entry = beside.run(obj("CircularPatternFeature", inputEntities=[obj("BRepBody", name="Body1")],
                                  axis=beside.axis(origin=(1, 0, 0)), quantity=fakes.param(4),
                                  totalAngle=fakes.param(2 * math.pi)))
    axis = kept(model, entry, "circular_pattern")["parameters"]["axis"]
    assert axis["origin"] == near(50, 30, 0)
    assert axis["dir"] == near(0, 1, 0)


def test_a_rectangular_pattern_runs_the_way_its_axis_stands():
    beside = Beside()
    model, entry = beside.run(obj("RectangularPatternFeature", inputEntities=[obj("BRepBody", name="Body1")],
                                  patternDistanceType=1, quantityOne=fakes.param(3), quantityTwo=fakes.param(1),
                                  directionOneEntity=beside.axis(), distanceOne=fakes.param(1)))
    assert kept(model, entry, "rectangular_pattern")["parameters"]["dir1"] == near(0, 1, 0)


def test_a_path_pattern_runs_the_way_its_line_stands():
    beside = Beside()
    line = obj("SketchLine", parentSketch=beside.sketch(),
               worldGeometry=obj("Line3D", startPoint=pt(0, 0, 0), endPoint=pt(10, 0, 0)))
    feature = path_pattern_feature(path=[NS(entity=beside.proxy(line), isOpposedToEntity=False)],
                                   inputEntities=[obj("ExtrudeFeature", name="Extrude1")],
                                   patternElements=fakes.pattern_elements([fakes.shift(0, i) for i in range(3)]))
    model, entry = beside.run(feature)
    assert kept(model, entry, "rectangular_pattern")["parameters"]["dir1"] == near(0, 1, 0)


# Planes.

def test_a_mirror_uses_the_plane_where_it_stands():
    beside = Beside()
    model, entry = beside.run(obj("MirrorFeature", mirrorPlane=beside.plane(),
                                  inputEntities=[obj("ExtrudeFeature", name="Extrude1")], isCombine=False))
    plane = kept(model, entry, "mirror")["plane"]
    assert plane["origin"] == near(50, 30, 0)
    assert plane["normal"] == near(0, 1, 0)


def test_a_split_body_uses_the_plane_where_it_stands():
    beside = Beside()
    model, entry = beside.run(obj("SplitBodyFeature", splittingTool=beside.plane(), splitBody=NS(name="Body1")))
    plane = kept(model, entry, "split")["plane"]
    assert plane["origin"] == near(50, 30, 0)
    assert plane["normal"] == near(0, -1, 0)


def _face(y0, y1, body=None):
    """A flat face at z = 1 cm, 4 cm wide, from y0 to y1."""
    corners = [pt(x, y, 1) for x, y in ((0, y0), (4, y0), (4, y1), (0, y1))]
    face = obj("BRepFace", geometry=obj("Plane"), area=(y1 - y0) * 4.0, pointOnFace=pt(2, (y0 + y1) / 2, 1),
               evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))),
               edges=[NS(geometry=obj("Line3D"))] * 4, vertices=[NS(geometry=corner) for corner in corners])
    face.body = body
    return face


@pytest.mark.parametrize("tool", ["plane", "line"])
def test_a_split_face_cuts_along_the_tool_where_it_stands(tool):
    beside = Beside()
    if tool == "plane":
        picked = beside.plane(origin=(-.5, 0, 0))
    else:
        sketch = beside.sketch()
        sketch.xDirection, sketch.yDirection = pt(1, 0, 0), pt(0, 1, 0)
        picked = beside.proxy(obj("SketchLine", parentSketch=sketch, worldGeometry=obj(
            "Line3D", startPoint=pt(-.5, 0, 1), endPoint=pt(-.5, 3, 1))))
    body = NS(name="Body1")
    top = _face(0, 3, body)
    body.faces = [top]
    model, entry = beside.run(obj("SplitFaceFeature", splittingTool=[picked], facesToSplit=[top],
                                  bodies=[NS(name="Body1", faces=[_face(0, 1.5), _face(1.5, 3)])]))
    plane = kept(model, entry, "split_face")["plane"]
    assert plane["origin"][1] == pytest.approx(15)
    assert [abs(v) for v in plane["normal"]] == near(0, 1, 0)


def test_a_draft_is_about_the_neutral_plane_where_it_stands():
    beside = Beside()
    model, entry = beside.run(obj(
        "DraftFeature", draftType=0, plane=beside.plane(origin=(0, 0, 0), normal=(0, 0, 1)),
        draftDefinition=obj("AngleExtentDefinition", angle=fakes.param(math.radians(5))),
        inputFaces=[_wall((4, 1.5, .5), (1, 0, 0))], faces=[_leaning(5)]))
    assert kept(model, entry, "draft")["parameters"]["neutral"]["origin"] == near(50, 20, 0)


def test_a_boundary_fill_plane_is_stated_where_it_stands():
    beside = Beside()
    half = NS(minPoint=pt(0, 0, 0), maxPoint=pt(2, 3, 1))
    cell = NS(isSelected=True, cellBody=NS(volume=6.0, boundingBox=half,
                                           physicalProperties=NS(centerOfMass=pt(1, 1.5, .5))))
    feature = obj("BoundaryFillFeature", operation=3, isRemoveTools=False,
                  tools=[obj("BRepBody", name="Body1"), beside.plane(origin=(2, 0, 0))],
                  bRepCells=[cell], bodies=[NS(name="Body2", volume=6.0, boundingBox=half,
                                               pointContainment=lambda point: 0)])
    import sys
    import types
    adsk = types.ModuleType("adsk")
    adsk.core = NS(Point3D=NS(create=pt))
    before = {name: sys.modules.get(name) for name in ("adsk", "adsk.core")}
    sys.modules.update({"adsk": adsk, "adsk.core": adsk.core})
    try:
        body = fakes.fake_body("Body1", 12.0, 38.0, (2.0, 1.5, 0.5))
        model, entry = beside.run(feature, bodies=[body], made=[body])
    finally:
        for name, module in before.items():
            sys.modules.pop(name) if module is None else sys.modules.update({name: module})
    assert kept(model, entry, "boundary_fill")["parameters"]["planes"] == [{"base": "XZ", "offset_mm": 40}]


# Points and holes.

def test_a_scale_is_about_the_point_where_it_stands():
    beside = Beside()
    point = beside.proxy(obj("ConstructionPoint", component=beside.other, geometry=pt(0, 0, 0)))
    after = obj("BRepBody", name="Body1", volume=96.0,
                boundingBox=NS(minPoint=pt(-5, -2, 0), maxPoint=pt(3, 4, 2)))
    model, entry = beside.run(obj("ScaleFeature", inputEntities=[_boxed("Body1", (4, 3, 1), 12.0)],
                                  isUniform=True, point=point, scaleFactor=fakes.param(2), bodies=[after]))
    assert kept(model, entry, "scale")["parameters"]["origin"] == near(50, 20, 0)


def hole(beside, **change):
    # A sketch of Other in its YZ plane, so the hole runs along Other's X.
    sketch = beside.sketch(origin=(0, 0, 0), x=(0, 1, 0), y=(0, 0, 1), z=(1, 0, 0))
    point = obj("SketchPoint", parentSketch=sketch, worldGeometry=pt(2, 1.5, 1))
    values = dict(holeType=0, holePositionDefinition=obj("SketchPointsHolePositionDefinition",
                                                         sketchPoints=[beside.proxy(point)]),
                  extentDefinition=obj("ThroughAllExtentDefinition"), holeDiameter=fakes.param(0.6))
    values.update(change)
    return beside.run(obj("HoleFeature", **values))


def test_a_hole_at_a_sketch_point_of_a_turned_component_is_drilled_where_it_stands():
    model, entry = hole(Beside())
    kept(model, entry, "hole")
    assert entry["positions"] == [near(35, 40, 10)]
    assert entry["direction"] == near(0, -1, 0)


def test_a_hole_up_to_a_plane_of_a_turned_component_ends_where_it_stands():
    beside = Beside()
    model, entry = hole(beside, extentDefinition=obj("ToEntityExtentDefinition",
                                                     toEntity=beside.plane(origin=(-1, 0, 0))))
    assert kept(model, entry, "hole")["extent"] == {"type": "distance", "distance_mm": pytest.approx(30)}


def test_a_hole_at_the_center_of_an_edge_of_a_turned_component_is_accepted_where_it_stands():
    beside = Beside()
    edge = beside.proxy(obj("BRepEdge", body=NS(parentComponent=beside.other),
                            geometry=obj("Circle3D", center=pt(1, 0, 0), normal=pt(0, 0, 1))))
    model, entry = beside.run(obj(
        "HoleFeature", holeType=0, position=pt(5, 3, 0), direction=pt(0, 0, -1),
        holePositionDefinition=obj("AtCenterHolePositionDefinition", edge=edge),
        extentDefinition=obj("ThroughAllExtentDefinition"), holeDiameter=fakes.param(0.6)))
    assert kept(model, entry, "hole")["positions"] == [near(50, 30, 0)]


# What can't be converted is refused by name.

class _Wedge:
    """A body with three faces that no turn leaves alike. `put` says where a step leaves each center."""
    objectType, name, isSolid = "adsk::fusion::BRepBody", "Body1", True

    def __init__(self, beside, put):
        self.beside, self.put, self.entityToken = beside, put, "wedge"

    @property
    def faces(self):
        put = self.put if self.beside.design.timeline.markerPosition > 2 else lambda *at: at
        return [fakes.face("Plane", area, put(*at)) for area, at in ((12, (2, 1.5, 1)), (3, (4, 1.5, .5)), (5, (1, 3, .5)))]


def _move_to_other(beside, put, **more):
    """A move that names an axis of component Other, says 1 cm along x, and leaves its body at `put`."""
    body = _Wedge(beside, put)
    definition = obj("MoveFeaturePointToPointDefinition", targetPoint=beside.axis(), transform=fakes.shift(1))

    class Bodies:
        """What the component holds: nothing until the extrude has made the body."""
        def __iter__(self):
            return iter([body] if beside.design.timeline.markerPosition > 1 else [])
    return beside.run(obj("MoveFeature", inputEntities=[body], definition=definition, **more),
                      bodies=Bodies(), made=[body])


@pytest.mark.parametrize("put,column", [
    (lambda x, y, z: (x + 1, y, z), (10, 0, 0)),  # stated in the part's own space
    (lambda x, y, z: (x, y + 1, z), (0, 10, 0)),  # stated in Other's, which stands turned by a quarter
])
def test_a_move_to_another_component_is_stated_as_its_body_shows(put, column):
    model, entry = _move_to_other(Beside(), put)
    kept(model, entry, "move")
    assert [row[3] for row in entry["matrix"]] == near(*column, 1)
    assert [row[:3] for row in entry["matrix"][:3]] == [near(1, 0, 0), near(0, 1, 0), near(0, 0, 1)]
    assert not [key for key in entry if key.startswith("_")]
    validate(model)


def test_a_move_to_another_component_can_be_stated_in_the_top_component():
    beside = Beside(_moved_by())
    beside.stands = [[0, 1, 0, 0], [-1, 0, 0, 7], [0, 0, 1, 0]]  # the part itself stands turned
    model, entry = _move_to_other(beside, lambda x, y, z: (x, y + 1, z))
    assert [row[3] for row in kept(model, entry, "move")["matrix"]] == near(0, 10, 0, 1)


def test_a_move_to_another_component_that_no_space_explains_is_refused():
    model, _ = _move_to_other(Beside(), lambda x, y, z: (x, y, z + 1))
    refused(model, "another component (Other) that stands elsewhere, and the faces of Body1 aren't where")


def test_a_move_along_an_edge_of_a_turned_component_needs_the_faces_of_its_body():
    beside = Beside()
    definition = obj("MoveFeatureTranslateAlongEntityDefinition", linearEntity=beside.axis(),
                     transform=fakes.shift(1))
    model, _ = beside.run(obj("MoveFeature", inputEntities=[obj("BRepBody", name="Body1")],
                              definition=definition))
    refused(model, "another component (Other)")


def test_a_move_along_an_edge_of_a_component_in_the_same_place_is_exported():
    beside = Beside(_moved_by())
    definition = obj("MoveFeatureTranslateAlongEntityDefinition", linearEntity=beside.axis(),
                     transform=fakes.shift(1))
    model, entry = beside.run(obj("MoveFeature", inputEntities=[obj("BRepBody", name="Body1")],
                                  definition=definition))
    kept(model, entry, "move")


def test_a_loft_rail_of_another_component_is_refused():
    beside = Beside()
    rail = obj("SketchLine", parentSketch=beside.sketch())
    rails = NS(count=2, isCenterLine=False, item=lambda i: NS(entity=[beside.proxy(rail)]))
    model, _ = beside.run(obj("LoftFeature", isClosed=False, centerLineOrRails=rails, loftSections=[]))
    refused(model, "loft guide rail or center line: its sketch curves were not exported")


def test_a_sketch_that_was_copied_earlier_is_refused_once_its_component_has_moved():
    beside = Beside()
    sketch = beside.sketch()
    line = sketch.sketchCurves.sketchLines[0]
    line.parentSketch = sketch
    cut = obj("ExtrudeFeature", profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
              taperAngle=fakes.param(0.0), parentComponent=beside.base,
              extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)))
    rib = obj("RibFeature", profile=[line], thickness=fakes.param(.1), isSymmetric=True, isDirectionFlipped=False,
              isNormalDirection=True, isExtendProfile=True, parentComponent=beside.base)
    design = fakes.fake_design([fakes.timeline_object(cut, "Step1"), fakes.timeline_object(rib, "Step2")])
    beside.base.bRepBodies = []
    design.allComponents = [beside.base]

    class Moving:
        name, component = "Other:1", beside.other

        @property
        def transform2(self):
            rows = TURNED if design.timeline.markerPosition == 0 else _moved_by(z=9)
            return NS(asArray=lambda: [float(v) for row in rows for v in row] + [0.0, 0.0, 0.0, 1.0])

    still = NS(name="Base:1", component=beside.base,
               transform2=NS(asArray=lambda: [1.0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]))
    beside.root.allOccurrences = [still, Moving()]
    model = extract_design(fakes.fake_app(), design)
    assert len([w for w in model["warnings"] if " skipped: " in w]) == 1, model["warnings"]  # not Step1
    refused(model, "doesn't stand where it did")


def test_a_step_reads_only_the_occurrences_it_needs_once():
    beside = Beside()
    reads = []

    class Counted:
        def __init__(self, name, component):
            self.name, self.component = name, component

        @property
        def transform2(self):
            reads.append(self.name)
            return NS(asArray=lambda: [1.0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])

    occurrences = [Counted("Base:1", beside.base), Counted("Other:1", beside.other),
                   *(Counted(f"Bolt:{i}", _named_component("Bolt")) for i in range(50))]
    beside.root.allOccurrences = occurrences
    beside.root.allOccurrencesByComponent = lambda component: [o for o in occurrences if o.component is component]
    beside.root.parentDesign.timeline = NS(markerPosition=3)
    before = places.begin()
    try:
        for _ in range(3):
            assert len(places.placed(beside.root, beside.other)) == 1
        assert reads == ["Other:1"]
        beside.root.parentDesign.timeline.markerPosition = 4
        places.placed(beside.root, beside.other)
        assert reads == ["Other:1"] * 2
    finally:
        places.end(before)
    places.placed(beside.root, beside.other)
    places.placed(beside.root, beside.other)
    assert reads == ["Other:1"] * 4  # outside an export nothing is kept


def test_a_trim_uses_the_plane_where_it_stands(monkeypatch):
    tool = obj("ConstructionPlane", geometry=obj("Plane", origin=pt(0, 0, 0), normal=pt(0, 1, 0)))
    turned = [0, -1, 0, 30, 1, 0, 0, 0, 0, 0, 1, 0]  # mm
    monkeypatch.setattr(features, "_from_other_component",
                        lambda raw, *_args, **_kwargs: (turned, "Other") if raw is tool else None)
    _, entry = cut_wall(tool=tool)
    assert entry["kind"] == "surface_trim", entry.get("reason")
    assert entry["plane"] == {"origin": [30, 0, 0], "normal": [-1, 0, 0]}


@pytest.mark.parametrize("kind", ["ConstructionAxis", "BRepEdge"])
def test_a_coil_stands_on_the_axis_where_it_stands(kind):
    beside = Beside()
    model, entry = beside.run(obj(
        "CoilFeature", taperAngle=fakes.param(0), section="circular", sectionPosition="center", axis=revolve_axis(beside, kind),
        isDirectionFlipped=False, operation=3, diameter=fakes.param(1), sectionSize=fakes.param(.1),
        pitch=fakes.param(.2), revolutions=fakes.param(3), isClockwise=False, startAngle=fakes.param(0)))
    parameters = kept(model, entry, "coil_native")["parameters"]
    assert parameters["base"] == near(50, 20, 0)
    assert parameters["axis"] == near(0, 1, 0)


@pytest.mark.parametrize("kind", ["rib", "web"])
def test_a_wall_on_a_sketch_of_another_component_is_refused(kind):
    beside = Beside()
    line = obj("SketchLine", parentSketch=beside.sketch())
    model, _ = beside.run(obj(kind.capitalize() + "Feature", profile=[beside.proxy(line)],
                              thickness=fakes.param(.1), isSymmetric=True, isDirectionFlipped=False,
                              isNormalDirection=True, isExtendProfile=True))
    refused(model, "must contain only curves of exported sketches")


# Where the occurrences of a component stand (extract/places.py).

def standing(name, component, x=0.0, inside=None):
    """An occurrence `x` cm along x, in the occurrence `inside`."""
    cells = [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    return NS(name=name, component=component, assemblyContext=inside, transform2=NS(asArray=lambda: cells))


def test_every_occurrence_of_a_component_is_listed_with_its_path():
    bolt, frame = NS(entityToken="bolt"), NS(entityToken="frame")
    outer = standing("Frame:1", frame)
    root = NS(entityToken="root", allOccurrences=[outer, standing("Bolt:1", bolt, 2, outer), standing("Bolt:2", bolt, 3)])
    assert [(path, cells[3]) for path, cells in places.placed(root, bolt)] == [
        (("Frame:1", "Bolt:1"), 20), (("Bolt:2",), 30)]
    assert places.placed(root, NS(entityToken="nut")) == []


def test_an_export_inside_another_one_keeps_its_reads():
    outer = places.begin()
    try:
        kept = places._READ
        inner = places.begin()
        assert inner is kept is places._READ
        places.end(inner)
        assert places._READ is kept
    finally:
        places.end(outer)
    assert places._READ is outer


@pytest.mark.parametrize("timeline", [None, NS(), NS(markerPosition=None)])
def test_without_a_position_every_place_is_read_again(timeline):
    bolt = NS(entityToken="bolt")
    root = NS(entityToken="root", allOccurrences=[standing("Bolt:1", bolt)], parentDesign=NS(timeline=timeline))
    before = places.begin()
    try:
        assert places.placed(root, bolt)[0][1][3] == 0
        root.allOccurrences = [standing("Bolt:1", bolt, 5)]
        assert places.placed(root, bolt)[0][1][3] == 50
    finally:
        places.end(before)


# Components that stand elsewhere on screen than in the timeline (extract/stray.py).

@pytest.fixture
def noted():
    """Notes components that stand at (on screen, in the timeline) cm along x, by occurrence name.
    None in the timeline can't be read there."""
    root = NS(entityToken="root")

    def note(**stands):
        rows = []
        for name, (screen, now) in stands.items():
            cells = [1, 0, 0, screen, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
            found = standing(name, NS(entityToken=name.split("_")[0]), now or 0.0)
            if now is None:
                del found.transform2
            rows.append((found, None, cells))
        rows.append((NS(component=NS(entityToken="lost")), None, cells))  # without a name it is passed over
        stray.note(NS(rootComponent=root), rows)
        return lambda one, other, *paths: stray.apart(root, key(one), key(other), *paths)

    def key(name):
        return component_key(NS(entityToken=name))
    stray.forget()
    yield note
    stray.forget()


def test_components_that_stand_as_in_the_timeline_are_not_apart(noted):
    apart = noted(arm=(1, 1), plate=(2, 2))
    assert not apart("arm", "plate") and stray._NOTED == {}


def test_a_component_that_moved_alone_is_apart_from_the_others_and_from_the_top(noted):
    apart = noted(arm=(5, 1), plate=(2, 2), lid=(3, 3))
    assert apart("arm", "plate") and apart("plate", "arm") and apart("arm", "root")
    assert not apart("plate", "lid") and not apart("plate", "root") and not apart("arm", "arm")


def test_components_that_moved_together_are_not_apart(noted):
    apart = noted(arm=(5, 1), plate=(6, 2))
    assert not apart("arm", "plate") and apart("arm", "root")


def test_a_component_that_cannot_be_read_in_the_timeline_is_apart(noted):
    assert noted(arm=(1, None), plate=(2, 2))("arm", "plate")


def test_a_path_picks_one_occurrence(noted):
    apart = noted(arm_1=(5, 1), arm_2=(1, 1), plate=(2, 2))
    assert apart("arm", "plate") and apart("arm", "plate", ("arm_1",))
    assert not apart("arm", "plate", ("arm_2",))


def test_the_notes_of_one_export_are_gone_after_it(noted):
    apart = noted(arm=(5, 1), plate=(2, 2))
    stray.forget()
    assert not apart("arm", "plate")


@pytest.mark.parametrize("direction, matrices, accepted", [
    (True, [[1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0] for x in (0, 20)], True),
    (False, [features._IDENTITY] * 2, True),
    (False, [features._IDENTITY] * 7, True),
])
def test_matching_occurrences_can_prove_a_placement(monkeypatch, direction, matrices, accepted):
    beside = Beside()
    monkeypatch.setattr(places, "placed", lambda root, component: [
        (str(i), matrix) for i, matrix in enumerate(matrices)])
    monkeypatch.setattr(stray, "apart", lambda *args: False)
    raw = obj("ConstructionAxis", component=beside.other)
    profile = NS(parentComponent=beside.root)
    assert features._from_other_component(raw, profile, True, "direction", direction=direction) is None


@pytest.mark.parametrize("count, mirrored", [(2, False), (7, False), (2, True)])
def test_distinct_occurrences_need_bounded_trials(monkeypatch, count, mirrored):
    beside = Beside()
    matrices = [[-1 if mirrored else 1, 0, 0, x * 20, 0, 1, 0, 0, 0, 0, 1, 0]
                for x in range(count)]
    monkeypatch.setattr(places, "placed", lambda root, component: [
        (str(i), matrix) for i, matrix in enumerate(matrices)])
    monkeypatch.setattr(stray, "apart", lambda *args: False)
    raw, profile = beside.sketch(), NS(parentComponent=beside.root)
    with pytest.raises(features.Unsupported, match="mirror image" if mirrored else "no single placement"):
        features._from_other_component(raw, profile, True, "sketch")
    choices = []
    def choose(found, why):
        choices.extend(found)
        return found[0]
    if count > 6 or mirrored:
        with pytest.raises(features.Unsupported):
            features._from_other_component(raw, profile, True, "sketch", choose=choose)
        assert not choices
    else:
        assert features._from_other_component(raw, profile, True, "sketch", choose=choose) is None
        assert choices == matrices


@pytest.mark.parametrize("trying", [False, True])
def test_ambiguous_profile_sketch_is_only_written_in_a_trial(monkeypatch, trying):
    beside = Beside()
    matrices = [list(features._IDENTITY), [1, 0, 0, 20, 0, 1, 0, 0, 0, 0, 1, 0]]
    monkeypatch.setattr(places, "placed", lambda root, component: [
        (str(i), matrix) for i, matrix in enumerate(matrices)])
    monkeypatch.setattr(stray, "apart", lambda *args: False)
    monkeypatch.setattr(features, "_copy_sketch", lambda *args: {
        "id": "s1", "name": "Guide", "kind": "sketch",
        "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}})
    ctx = NS(resolve=lambda *args: None, sketch_ids={}, copied_sketches={}, copied_sources={},
             checked_sketches=set(), home=None, tries=lambda *args: trying, warn=lambda *args: None)
    sketch = beside.sketch()
    feature = NS(parentComponent=beside.root)
    if not trying:
        with pytest.raises(features.Unsupported, match="no single placement"):
            features.input_sketch(feature, sketch, sketch, "s1", "Raise", "profile", ctx, False, False)
        assert not getattr(ctx, "placement_ways", None)
        return
    row = features.input_sketch(feature, sketch, sketch, "s1", "Raise", "profile", ctx, False, False)
    entry = {"id": "t1", "name": "Raise", "kind": "extrude", "sketch": "s1"}
    features.placement_ways(entry, ctx)
    way = entry["other_ways"][0]
    assert way["if_shape_differs"]
    other, step = way["steps"]
    assert row["plane"]["origin"] == [0, 0, 0]
    assert other["plane"]["origin"] == [20, 0, 0]
    assert other["id"] == step["sketch"] != row["id"]
