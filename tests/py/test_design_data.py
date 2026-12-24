"""What belongs to a design besides its shape: names, materials, construction geometry, and views."""

import pytest

import fakes
from extract import design_data, extract_design
from fakes import NS
from test_assembly import assembly_design, occurrence
from test_extract import box_design, validate


class Refusing(NS):
    """A Fusion object that raises for the properties named in `refused`."""

    def __getattribute__(self, name):
        if name in object.__getattribute__(self, "__dict__").get("refused", ()):
            raise RuntimeError(f"3 : no {name}")
        return object.__getattribute__(self, name)


def exported(design):
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def with_material(design, name="Steel, Mild", volume=12.0, **stated):
    body = design.allComponents[-1].bRepBodies[0]
    body.material = NS(name=name)
    vars(body.physicalProperties).update(stated or dict(mass=volume * .00785, density=.00785))
    return design


def test_a_design_without_design_data_is_exported_as_before():
    model = exported(box_design()[0])
    assert model["warnings"] == []
    assert not {"properties", "design_data", "construction"} & set(model)
    assert "material" not in model["bodies"][0]


def test_part_number_and_description():
    design, _ = box_design()
    design.rootComponent = NS(name="Block v3", partNumber="P-100", description=" A block \x07\n for tests ",
                              occurrences=[], bRepBodies=design.allComponents[0].bRepBodies)
    model = exported(design)
    assert model["properties"] == {"part_number": "P-100", "description": "A block \n for tests"}
    assert model["warnings"] == []


@pytest.mark.parametrize("number", ["Block v3", "Block", "", None])
def test_a_part_number_that_repeats_the_name_is_left_out(number):
    design, _ = box_design()
    design.rootComponent = NS(name="Block v3", partNumber=number, description="", occurrences=[], bRepBodies=[])
    assert "properties" not in exported(design)


def test_a_part_number_that_fusion_refuses_leaves_the_description():
    design, _ = box_design()
    design.rootComponent = Refusing(name="Block", refused=("partNumber",), description="A block", occurrences=[],
                                    bRepBodies=[])
    model = exported(design)
    assert model["properties"] == {"description": "A block"}
    assert model["warnings"] == ["Info: Block: part number: Fusion couldn't give it: 3 : no partNumber; left out"]
    assert [row["kind"] for row in model["timeline"]] == ["sketch", "extrude"]


def test_a_part_of_an_assembly_has_its_own_properties():
    design, leaf = assembly_design()
    leaf.partNumber, leaf.description = "P-7", "Leaf"
    model = exported(design)
    (part,) = model["assembly"]["documents"].values()
    assert part["properties"] == {"part_number": "P-7", "description": "Leaf"}


@pytest.mark.parametrize("stated", [
    dict(mass=.0942, density=.00785), dict(mass=.0942), dict(density=.00785)])
def test_a_body_states_its_material(stated):
    model = exported(with_material(box_design()[0], **stated))
    assert model["bodies"][0]["material"] == {"name": "Steel, Mild", "density_g_cm3": 7.85}
    assert model["warnings"] == []


@pytest.mark.parametrize("stated", [
    dict(mass=.0942, density=7.85), dict(mass=0.0), dict(density=float("nan")), dict(other=1)])
def test_a_material_without_a_certain_density_is_left_out(stated):
    model = exported(with_material(box_design()[0], **stated))
    assert "material" not in model["bodies"][0]
    assert model["warnings"] == [
        "Info: the material of these bodies is left out, because Fusion doesn't give its name and a certain density: "
        "Body1 (Steel, Mild)"]


def plane(z, name="Plane1", **more):
    entity = fakes.obj("ConstructionPlane", geometry=NS(origin=fakes.pt(1, 2, z), normal=fakes.pt(0, 0, 1)), **more)
    return fakes.timeline_object(entity, name)


def offset_from(target):
    return fakes.obj("ConstructionPlaneOffsetDefinition", planarEntity=target)


def origin_plane(name, normal, at=0.0):
    return fakes.obj("ConstructionPlane", name=name, geometry=NS(origin=fakes.pt(0, 0, at), normal=fakes.pt(*normal)))


def test_planes_follow_what_they_are_offset_from():
    first = plane(2, "Shelf", definition=offset_from(origin_plane("XY", (0, 0, 1))))
    second = plane(1.5, "Below", definition=offset_from(first.entity))
    model = exported(box_design([first, second])[0])
    assert [(row["id"], row["kind"], row["name"], row["after"], row["base"], row["offset_mm"])
            for row in model["construction"]] == [
        ("k1", "plane", "Shelf", "t3", "XY", 20), ("k2", "plane", "Below", "t4", "k1", -5)]
    assert model["warnings"] == []


def test_an_offset_from_the_xz_plane_counts_the_other_way():
    entity = fakes.obj("ConstructionPlane", geometry=NS(origin=fakes.pt(0, 3, 0), normal=fakes.pt(0, 1, 0)),
                       definition=offset_from(origin_plane("XZ", (0, 1, 0))))
    (row,) = exported(box_design([fakes.timeline_object(entity, "Side")])[0])["construction"]
    assert (row["base"], row["offset_mm"]) == ("XZ", -30)


@pytest.mark.parametrize("target", [
    origin_plane("XY", (0, 1, 0)), origin_plane("XY", (0, 0, 1), at=1.0), fakes.obj("BRepFace"), None])
def test_a_plane_that_does_not_fit_its_base_stands_where_it_is(target):
    model = exported(box_design([plane(2, definition=offset_from(target))])[0])
    (row,) = model["construction"]
    assert "base" not in row and row["plane"]["origin"] == [10, 20, 20]
    assert model["warnings"] == ["Info: these construction items stand where Fusion shows them, but no longer follow "
                                 "what they were made from: Plane1 (offset)"]


def axis_and_point():
    line = NS(origin=fakes.pt(1, 0, 0), direction=fakes.pt(0, 0, 2))
    return [fakes.timeline_object(fakes.obj("ConstructionAxis", geometry=line, definition=fakes.obj(
                "ConstructionAxisTwoPlanesDefinition")), "Axis1"),
            fakes.timeline_object(fakes.obj("ConstructionPoint", geometry=fakes.pt(1, 2, 3)), "Point1")]


def test_axes_and_points():
    model = exported(box_design(axis_and_point())[0])
    assert model["construction"] == [
        {"id": "k1", "kind": "axis", "name": "Axis1", "after": "t2", "origin": [10, 0, 0], "direction": [0, 0, 1]},
        {"id": "k2", "kind": "point", "name": "Point1", "after": "t2", "point": [10, 20, 30]}]
    assert [row["kind"] for row in model["timeline"]] == ["sketch", "extrude"]
    assert model["warnings"] == ["Info: these construction items stand where Fusion shows them, but no longer follow "
                                 "what they were made from: Axis1 (two planes)"]


def test_an_axis_without_a_place_is_skipped_as_before():
    model = exported(box_design([fakes.timeline_object(fakes.obj("ConstructionAxis"), "Axis1")])[0])
    assert "construction" not in model
    assert model["warnings"] == ["Info: Axis1: ConstructionAxis carries no geometry; skipped"]


@pytest.mark.parametrize("folder", [True, False])
def test_hidden_construction_items(folder):
    design, _ = box_design(axis_and_point())
    component = design.allComponents[0]
    component.isConstructionFolderLightBulbOn = folder
    component.constructionAxes = [NS(name="Axis1", isLightBulbOn=False)]
    component.constructionPoints = [NS(name="Point1", isLightBulbOn=True)]
    assert [row.get("visible") for row in exported(design)["construction"]] == [False, None if folder else False]


def in_assembly(owner_of):
    """The box assembly with an axis and a point at the start of its timeline."""
    design, leaf = assembly_design()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    added = axis_and_point()
    for entry in added:
        entry.entity.component = owner_of(design, leaf)
    design.timeline = fakes.Timeline([*added, *entries])
    return exported(design)


def test_an_axis_of_a_part_in_an_assembly():
    model = in_assembly(lambda design, leaf: leaf)
    (part,) = model["assembly"]["documents"].values()
    assert [(row["name"], row["after"]) for row in part["construction"]] == [("Axis1", None), ("Point1", None)]
    assert [row["kind"] for row in part["timeline"]] == ["sketch", "extrude"]


def test_an_axis_alone_makes_no_part():
    model = in_assembly(lambda design, leaf: design.rootComponent)
    assert len(model["assembly"]["documents"]) == 1
    assert model["warnings"] == [
        "Info: these construction axes and points aren't exported, because the component they are in holds no body "
        "and no step: Axis1, Point1"]


def grouped(design, first, last):
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.GroupedTimeline(entries, first, last)
    design.timeline.group.isCollapsed = False
    return design


def groups(rows):
    return [(row["name"], row.get("group", {}).get("name")) for row in rows]


def test_steps_state_their_timeline_group():
    model = exported(grouped(box_design([plane(2)] + axis_and_point())[0], 1, 3))
    assert groups(model["timeline"]) == [("Sketch1", None), ("Extrude1", "Group1"), ("Plane1", "Group1")]
    assert groups(model["construction"]) == [("Plane1", "Group1"), ("Axis1", "Group1"), ("Point1", None)]
    assert len({row["group"]["id"] for row in model["timeline"] if "group" in row}) == 1


def test_the_part_of_an_assembly_keeps_its_timeline_group():
    model = exported(grouped(assembly_design()[0], 0, 0))
    (part,) = model["assembly"]["documents"].values()
    assert groups(part["timeline"]) == [("Sketch1", "Group1"), ("Extrude1", None)]
    assert model["warnings"] == []


def test_a_group_whose_steps_are_not_certain_is_named():
    design = grouped(box_design()[0], 0, 1)
    type(design.timeline.group).count = 1
    design.timeline.group.item = lambda index: NS(name="Another")
    model = exported(design)
    assert groups(model["timeline"]) == [("Sketch1", None), ("Extrude1", None)]
    assert model["warnings"] == ["Info: these timeline groups aren't exported, because their steps can't be told: Group1"]


def camera(kind=1, eye=(0, -10, 0), **more):
    return NS(**{**dict(eye=fakes.pt(*eye), target=fakes.pt(0, 0, 0), upVector=fakes.pt(0, 0, 1), cameraType=kind,
                        perspectiveAngle=.5), **more})


def test_units_and_named_views():
    design, _ = box_design()
    design.unitsManager = NS(defaultLengthUnits="in")
    design.namedViews = [NS(name="Top", isBuiltIn=True, camera=None),
                         NS(name="Close", isBuiltIn=False, camera=camera()),
                         NS(name="Flat", isBuiltIn=False, camera=camera(0))]
    model = exported(design)
    found = model["design_data"]
    assert found["units"] == "in"
    assert found["views"] == [
        {"name": "Close", "eye_mm": [0, -100, 0], "target_mm": [0, 0, 0], "up": [0, 0, 1],
         "fov_deg": pytest.approx(28.6478897565)},
        {"name": "Flat", "eye_mm": [0, -100, 0], "target_mm": [0, 0, 0], "up": [0, 0, 1]}]
    assert model["warnings"] == ["Info: these named views look the same way in SolidCraft, but how far they are zoomed "
                                 "in can differ: Flat"]


def test_what_fusion_refuses_leaves_the_rest_alone():
    design, _ = box_design()
    design.unitsManager = Refusing(refused=("defaultLengthUnits",))
    design.namedViews = [NS(name="Bad", isBuiltIn=False, camera=camera(eye=(0, 0, 0))),
                         NS(name="Good", isBuiltIn=False, camera=camera())]
    model = exported(design)
    assert [view["name"] for view in model["design_data"]["views"]] == ["Good"]
    assert model["warnings"] == [
        "Info: the design's units: Fusion couldn't give it: 3 : no defaultLengthUnits; left out",
        "Info: the named view Bad could not be read: its eye and its target don't state a direction; left out"]


def test_an_assembly_has_the_data_of_the_whole_design():
    design, _ = assembly_design()
    design.unitsManager = NS(defaultLengthUnits="cm")
    design.rootComponent.description = "Two blocks"
    model = exported(design)
    assert model["design_data"] == {"units": "cm"}
    assert model["properties"] == {"description": "Two blocks"}
    assert "properties" not in next(iter(model["assembly"]["documents"].values()))


def test_selection_sets():
    design, sketch = box_design([plane(2)])
    body = design.allComponents[0].bRepBodies[0]
    body.objectType = "adsk::fusion::BRepBody"
    face = fakes.obj("BRepFace", body=body, pointOnFace=fakes.pt(1, 2, 3))
    edge = fakes.obj("BRepEdge", body=body, pointOnEdge=fakes.pt(0, 0, 1))
    shelf = fakes.obj("ConstructionPlane", name="Plane1")
    lost = Refusing(refused=("body",), objectType="adsk::fusion::BRepFace", pointOnFace=fakes.pt(0, 0, 0))
    design.selectionSets = [NS(name="Mine", entities=[body, face, edge, shelf, sketch, lost]),
                            Refusing(name="Bad", refused=("entities",))]
    model = exported(design)
    assert model["design_data"]["selections"] == [{"name": "Mine", "others": 2, "items": [
        {"kind": "body", "name": "Body1"}, {"kind": "face", "name": "Body1", "point_mm": [10, 20, 30]},
        {"kind": "edge", "name": "Body1", "point_mm": [0, 0, 10]}, {"kind": "plane", "name": "Plane1"}]}]
    assert model["warnings"] == ["Info: the selection set Bad could not be read: 3 : no entities; left out"]


@pytest.mark.parametrize("placed", [True, False])
def test_a_selected_face_of_a_placed_part_needs_its_placement(placed):
    design, leaf = assembly_design()
    body = fakes.obj("BRepBody", name="Body1", parentComponent=leaf)
    face = fakes.obj("BRepFace", body=body, pointOnFace=fakes.pt(1, 2, 3),
                     assemblyContext=design.rootComponent.occurrences[0] if placed else None)
    design.selectionSets = [NS(name="Mine", entities=[body, face])]
    (row,) = exported(design)["design_data"]["selections"]
    assert row["items"][0] == {"kind": "body", "name": "Body1", "document": "c1"}
    assert (len(row["items"]), row["others"]) == ((2, 0) if placed else (1, 1))


def test_a_hidden_bodies_folder_hides_its_bodies():
    design, _ = box_design()
    design.allComponents[0].isBodiesFolderLightBulbOn = False
    assert [body["visible"] for body in exported(design)["bodies"]] == [False]


def configured(names, active):
    design, _ = box_design()
    design.isConfiguredDesign = True
    design.configurationTopTable = NS(rows=[NS(name=name) for name in names], activeRow=NS(name=active))
    return design


def test_the_other_configurations_are_named():
    assert exported(configured(["Short", "Long", "Wide"], "Long"))["warnings"] == [
        "Info: only the active configuration Long is exported. Other configurations of the design: 2 (Short, Wide)"]
    assert exported(configured(["Short"], "Short"))["warnings"] == []


def test_configurations_that_fusion_refuses_are_said():
    design = configured(["Short"], "Short")
    design.configurationTopTable = Refusing(refused=("rows",))
    assert exported(design)["warnings"] == [
        "Info: the design has configurations, but Fusion couldn't list them: 3 : no rows. Only the active one is exported"]


@pytest.mark.parametrize("direct", [True, False])
def test_images_are_named_without_a_timeline(direct):
    design = NS(designType=0 if direct else 1, allComponents=[
        NS(name="Block", canvases=[NS(name="Front")], decals=[NS(name="Logo")])])
    model = design_data.attach({"warnings": []}, design)
    assert model == {"warnings": [
        "Info: Block/Front: the canvas isn't carried over; its image is missing from the export",
        "Info: Block/Logo: the decal isn't carried over; the faces under it come out without its image"] if direct else []}


def test_a_subassembly_without_a_body_loses_its_description_with_a_note():
    design, _ = assembly_design()
    first, second = design.rootComponent.occurrences
    group = NS(name="Group", entityToken="group", bRepBodies=[], occurrences=[first], description="Both")
    design.rootComponent.occurrences = [occurrence("Group:1", group), second]
    design.allComponents.append(group)
    assert exported(design)["warnings"] == [
        "Info: the part number and the description of these subassemblies are left out, because SolidCraft gets only "
        "the parts in them: Group"]
