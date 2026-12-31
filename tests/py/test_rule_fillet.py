"""Rule fillets, which hold faces or features and no edge sets, and full round fillets."""

import copy
import math

import pytest

import fakes
from extract import extract_design, full_round
from extract.common import Context
from extract.features import Unsupported, extract_fillet
from extract.start_shape import used_bodies
from fakes import NS, obj, pt
from test_extract import box_design, validate
from test_fillet_faces import (BACK, BOTTOM, FRONT, LEFT, R, TOP, TOP_EDGES, Block, evaluator, fusion,  # noqa: F401
                               points, rounded_top)


def settings(every=(), one=(), two=(), **change):
    return NS(**{**dict(ruleType=0 if every else 1, topologyType=0, isConstantRadius=True, radius=fakes.param(R),
                        facesOrFeatures=list(every), facesOrFeaturesOne=list(one), facesOrFeaturesTwo=list(two)),
                 **change})


def step(rule, made, suppressed=False, **attrs):
    """What a rule fillet comes over as. Its faces are only there just after the step."""
    holder = []

    class Fillet(NS):
        @property
        def faces(self):
            return made if holder[0].timeline.markerPosition == 3 else []
    fillet = Fillet(**{**dict(objectType="adsk::fusion::FilletFeature", entityToken="rule", name="Rule1",
                              filletFeatureType=1, ruleFilletSettings=rule, edgeSets=None), **attrs})
    holder.append(box_design([fakes.timeline_object(fillet, "Rule1", suppressed)])[0])
    model = extract_design(fakes.fake_app(), holder[0])
    validate(model)
    return model["timeline"][-1]


def test_all_edges_of_a_face():
    block = Block()
    entry = step(settings([block.faces[TOP]]), rounded_top(block))
    assert (entry["kind"], entry["tangent_chain"], entry["edge_sets"][0]["radius_mm"]) == ("fillet", False, 2)
    assert points(entry) == TOP_EDGES


def test_only_the_edges_between_two_sides():
    block = Block()
    entry = step(settings(one=[block.faces[TOP]], two=[block.faces[LEFT], block.faces[BOTTOM]]),
                 [block.round(TOP, LEFT)])
    assert points(entry) == [[0, 15, 10]]


@pytest.mark.parametrize("change, attrs, why", [
    (dict(topologyType=1), {}, "only the edges that stick out"),
    (dict(isConstantRadius=False, radius=None), {}, "two different offsets"),
    ({}, dict(ruleFilletSettings=None), "Fusion doesn't give its settings"),
    ({}, dict(suppressed=True), "the step is suppressed"),
    ({}, dict(filletFeatureType=2), "full round fillet"),
])
def test_rules_that_are_refused_by_name(change, attrs, why):
    block = Block()
    entry = step(settings([block.faces[TOP]], **change), rounded_top(block), **attrs)
    assert entry["kind"] == "unsupported"
    assert entry["reason"].startswith("FilletFeature Rule1: ")
    assert why in entry["reason"]


def test_a_rule_whose_result_rounds_less_is_refused():
    block = Block()
    entry = step(settings([block.faces[TOP]]), [block.round(TOP, side) for side in (LEFT, FRONT, BACK)])
    assert "was rounded" in entry["reason"]


def test_two_sides_without_an_edge_between_them():
    block = Block()
    entry = step(settings(one=[block.faces[TOP]], two=[block.faces[BOTTOM]]), [])
    assert "no edge lies between them" in entry["reason"]


def test_the_body_of_a_rule_fillet_is_the_one_of_its_faces():
    block = Block()
    for rule in (settings([block.faces[TOP]]), settings(one=[block.faces[TOP]], two=[])):
        fillet = obj("FilletFeature", filletFeatureType=1, ruleFilletSettings=rule, edgeSets=None)
        assert used_bodies(fillet, {"kind": "fillet"}) == [block.body]


# Full rounds. The part is a wall that runs along y from 0 to 5 cm, with its outline in x and z.

LONG = 5
WALL = [(0, 0), (1, 0), (1, 3), (0, 3)]  # its faces: 0 the bottom, 1 the right side, 2 the top, 3 the left side


class Wall:
    """An outline (counterclockwise) drawn out along y. Edge i runs along y at its corner i, between the faces
    i - 1 and i. The faces at y = 0 and y = 5 are `ends`."""

    def __init__(self, outline=WALL, kind="Plane"):
        self.outline = outline
        self.body = NS(name="Body1", objectType="adsk::fusion::BRepBody", entityToken="body")
        self.faces = []
        for (x, z), (u, w) in zip(outline, outline[1:] + outline[:1]):
            size = math.hypot(u - x, w - z)
            self.faces.append(self.flat(((w - z) / size, 0, (x - u) / size), ((x + u) / 2, LONG / 2, (z + w) / 2), kind))
        middle = [sum(p[i] for p in outline) / len(outline) for i in (0, 1)]
        self.ends = [self.flat((0, way, 0), (middle[0], y, middle[1])) for way, y in ((-1, 0), (1, LONG))]
        self.edges = [self.line((x, 0, z), (x, LONG, z), self.faces[i - 1], self.faces[i])
                      for i, (x, z) in enumerate(outline)]
        self.rims = [[self.line((x, y, z), (u, y, w), face, end) for face, (x, z), (u, w) in zip(
            self.faces, outline, outline[1:] + outline[:1])] for end, y in zip(self.ends, (0, LONG))]

    def flat(self, normal, point, kind="Plane"):
        def nearest(p):
            off = sum((a - b) * n for a, b, n in zip(p, point, normal))
            return tuple(a - off * n for a, n in zip(p, normal))
        face = obj("BRepFace", body=self.body, edges=[], pointOnFace=pt(*point),
                   geometry=NS(objectType="adsk::core::" + kind, normal=pt(*normal), origin=pt(*point)),
                   evaluator=evaluator(nearest, lambda p: normal, lambda p: True))
        face.loops = [NS(isOuter=True, edges=face.edges)]
        return face

    def line(self, a, b, *faces):
        edge = obj("BRepEdge", body=self.body, faces=list(faces), geometry=NS(objectType="adsk::core::Line3D"),
                   pointOnEdge=pt(*[(p + q) / 2 for p, q in zip(a, b)]),
                   startVertex=NS(geometry=pt(*a)), endVertex=NS(geometry=pt(*b)))
        edge.tangentiallyConnectedEdges = [edge]
        for face in faces:
            face.edges.append(edge)
        return edge


def cylinder(x, z, radius, reaches=lambda way: way[1] > 0, inward=False):
    """A round face along y. `reaches` says for which directions (x, z) from its axis it is there."""
    def outward(p):
        size = math.hypot(p[0] - x, p[2] - z) or 1
        return ((p[0] - x) / size, 0, (p[2] - z) / size)

    def nearest(p):
        way = outward(p)
        return (x + radius * way[0], p[1], z + radius * way[2])
    normal = (lambda p: tuple(-v for v in outward(p))) if inward else outward
    return obj("BRepFace", edges=[], evaluator=evaluator(nearest, normal, lambda p: reaches(outward(p)[::2])),
               geometry=NS(objectType="adsk::core::Cylinder", axis=pt(0, 1, 0), origin=pt(x, 0, z), radius=radius))


def halves(x, z, radius):
    """What two rounds leave: a face for each half of the round."""
    return [cylinder(x, z, radius, lambda way, side=side: way[1] > 0 and way[0] * side > 0) for side in (-1, 1)]


def edge_set(radius, *edges):
    return obj("ConstantRadiusFilletEdgeSet", edges=list(edges), radius=fakes.param(radius), isTangentChain=False)


def rounded(made, suppressed=False, **attrs):
    """The rows and the notes of a fillet that makes the faces `made`, which are only there just after it."""
    holder = []

    class Fillet(NS):
        @property
        def faces(self):
            return made if holder[0].timeline.markerPosition == 3 else []
    fillet = Fillet(**{**dict(objectType="adsk::fusion::FilletFeature", entityToken="round", name="Round",
                              filletFeatureType=0, edgeSets=None), **attrs})
    holder.append(box_design([fakes.timeline_object(fillet, "Round", suppressed)])[0])
    model = extract_design(fakes.fake_app(), holder[0])
    validate(model)
    return model["timeline"][2:], model["warnings"]


class Unreadable:
    """The edge sets of a full round: Fusion counts one, and then refuses to give it."""
    count = 1

    def item(self, index):
        raise RuntimeError("2 : InternalValidationError : res")


def picks(wall, **change):
    """Fusion's own full round of the top, as a real one gave it: one face, two lists, and edge sets that
    can't be read."""
    return dict(filletFeatureType=2, edgeSets=Unreadable(), fullRoundFilletFaceSets=[NS(**{**dict(
        centerFace=wall.faces[2], sideOneFaces=[wall.faces[3]], sideTwoFaces=[wall.faces[1]],
        areAutomaticSideFaces=False), **change})])


FACES = [[0, 25, 15], [5, 25, 30], [10, 25, 15]]


def near(got, want):
    return [pytest.approx(row) for row in want] == got


def test_a_full_round_becomes_its_three_faces():
    (entry,), notes = rounded([cylinder(.5, 2.5, .5)], **picks(Wall()))
    assert (entry["kind"], entry["name"], entry["fillet_type"]) == ("fillet", "Round", "full_round")
    assert near(entry["faces"], FACES)
    assert "edge_sets" not in entry and "other_ways" not in entry
    assert not any(key.startswith("_") for key in entry)
    assert any("only SolidCraft 0.71 and newer" in note for note in notes)


def test_two_rounds_of_half_the_thickness_become_a_full_round():
    wall = Wall()
    (entry,), notes = rounded(halves(.5, 2.5, .5), edgeSets=[edge_set(.5, wall.edges[3], wall.edges[2])])
    assert (entry["name"], entry["fillet_type"]) == ("Round", "full_round")
    assert "_narrow_rounds" not in entry
    assert near(entry["faces"], FACES)
    assert any("use up the whole wall" in note for note in notes)
    # A SolidCraft without full rounds gets the two rounds.
    way, = entry["other_ways"]
    plain, = way["steps"]
    assert (plain["name"], plain["tangent_chain"]) == ("Round", False)
    assert plain["edge_sets"] == [{"radius_mm": 5, "edges": [{"point": [0, 25, 30]}, {"point": [10, 25, 30]}]}]


def test_the_two_rounds_may_be_in_two_sets_and_other_edges_follow():
    wall = Wall()
    made = halves(.5, 2.5, .5) + [cylinder(.2, .2, .2)]
    (first, second), _ = rounded(made, edgeSets=[
        edge_set(.5, wall.edges[2]), edge_set(.2, wall.edges[0]), edge_set(.5, wall.edges[3])])
    assert (first["name"], first["fillet_type"]) == ("Round_s1", "full_round")
    assert near(first["faces"], FACES[::-1])
    assert (second["name"], second["tangent_chain"]) == ("Round_s2", False)
    assert second["edge_sets"] == [{"radius_mm": 2, "edges": [{"point": [0, 25, 0]}]}]


@pytest.mark.parametrize("outline, radius", [
    (WALL, .49),                                # a flat strip stays between the two rounds
    ([(0, 0), (1.2, 0), (1, 3), (0, 3)], .5),   # the sides aren't parallel
])
def test_other_pairs_of_rounds_stay_two_rounds(outline, radius):
    wall = Wall(outline)
    (entry,), _ = rounded(halves(.5, 3 - radius, radius), edgeSets=[edge_set(radius, wall.edges[3], wall.edges[2])])
    assert "fillet_type" not in entry and len(entry["edge_sets"][0]["edges"]) == 2


def test_two_rounds_whose_corner_another_edge_shares_stay_as_they_are():
    # SolidCraft may refuse that corner, but a full round could never make it.
    wall = Wall()
    (entry,), _ = rounded(halves(.5, 2.5, .5),
                          edgeSets=[edge_set(.5, wall.edges[3], wall.edges[2]), edge_set(.1, wall.rims[0][2])])
    assert entry["kind"] == "fillet" and "fillet_type" not in entry
    assert [row["radius_mm"] for row in entry["edge_sets"]] == [5, 1]


@pytest.mark.parametrize("made", [
    [cylinder(.5, 2.4, .5)],                             # its axis is too low
    [cylinder(.5, 2.5, .4)],                             # another radius
    [cylinder(.5, 2.5, .5, lambda way: way[0] < 0 < way[1])],  # only one half of it
    [],
])
def test_a_result_that_shows_another_round_is_refused(made):
    wall = Wall()
    for attrs in (picks(wall), dict(edgeSets=[edge_set(.5, wall.edges[3], wall.edges[2])])):
        (entry,), _ = rounded(made, **attrs)
        assert entry["kind"] == "unsupported" and "full round fillet: " in entry["reason"]


def test_a_full_round_that_made_another_face_is_refused():
    (entry,), _ = rounded([cylinder(.5, 2.5, .5), cylinder(.2, .2, .2)], **picks(Wall()))
    assert "also made a face" in entry["reason"]


@pytest.mark.parametrize("wall, change, why", [
    (Wall([(0, 0), (1.2, 0), (1, 3), (0, 3)]), {}, "aren't parallel"),
    (Wall(kind="Cylinder"), {}, "its first side face isn't flat (Cylinder)"),
    (Wall(), dict(centerFace=None), "gives nothing for the face to round (centerFace)"),
    (Wall(), dict(sideOneFaces=[NS(objectType="adsk::fusion::BRepEdge")]), "something other than faces"),
])
def test_a_full_round_that_solidcraft_can_not_make_is_refused(wall, change, why):
    (entry,), _ = rounded([cylinder(.5, 2.5, .5)], **picks(wall, **change))
    assert entry["kind"] == "unsupported" and why in entry["reason"]


def test_several_faces_for_one_side_are_refused():
    wall = Wall()
    (entry,), _ = rounded([cylinder(.5, 2.5, .5)], **picks(wall, sideOneFaces=[wall.faces[3], wall.faces[0]]))
    assert "its first side is 2 faces" in entry["reason"]


def test_a_missing_name_is_refused_by_name():
    wall = Wall()
    without = NS(centerFace=wall.faces[2], sideOneFaces=[wall.faces[3]])
    (entry,), _ = rounded([cylinder(.5, 2.5, .5)], filletFeatureType=2, fullRoundFilletFaceSets=[without])
    assert "there is no sideTwoFaces" in entry["reason"]
    (entry,), _ = rounded([cylinder(.5, 2.5, .5)], filletFeatureType=2, fullRoundFilletFaceSets=[])
    assert "fullRoundFilletFaceSets is empty" in entry["reason"]
    (entry,), _ = rounded([cylinder(.5, 2.5, .5)], filletFeatureType=2)
    assert "there is no fullRoundFilletFaceSets" in entry["reason"]


def test_a_suppressed_full_round_is_refused():
    (entry,), _ = rounded([], suppressed=True, **picks(Wall()))
    assert entry["kind"] == "unsupported" and "the step is suppressed" in entry["reason"]


def test_two_suppressed_rounds_stay_two_rounds():
    wall = Wall()
    (entry,), _ = rounded([], suppressed=True, edgeSets=[edge_set(.5, wall.edges[3], wall.edges[2])])
    assert "fillet_type" not in entry and len(entry["edge_sets"][0]["edges"]) == 2


def test_the_floor_of_a_slot_is_no_full_round():
    # The slot is open at the top: its sides are the faces 3 and 5, and its floor is the face 4.
    slot = Wall([(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3)])
    with pytest.raises(Unsupported, match="the floor of a slot"):
        full_round.shape_of(slot.faces[3], slot.faces[4], slot.faces[5])


SLOT = [(0, 0), (3.2, 0), (3.2, 3), (2.2, 3), (2.2, 1), (1, 1), (1, 3), (0, 3)]


def slot_picks(slot):
    return picks(slot, centerFace=slot.faces[4], sideOneFaces=[slot.faces[3]], sideTwoFaces=[slot.faces[5]])


def slot_round(x=1.6, z=1.6, radius=.6, inward=True, reaches=lambda way: way[1] < 0):
    return cylinder(x, z, radius, reaches, inward=inward)


def read_slot(slot, made, trying=True):
    ctx = Context()
    ctx.trying = trying
    feature = obj("FilletFeature", name="Round", faces=made, **slot_picks(slot))
    entry = extract_fillet(feature, "t3", "Round", False, ctx)
    full_round.settle(feature, entry, ctx)
    return entry, ctx


def test_a_slot_floor_is_only_tried_as_rounds():
    slot = Wall(SLOT)
    (refused,), _ = rounded([slot_round()], **slot_picks(slot))
    assert refused["kind"] == "unsupported" and "the floor of a slot" in refused["reason"]
    ctx = Context()
    feature = obj("FilletFeature", **slot_picks(slot))
    with pytest.raises(Unsupported, match="the floor of a slot"):
        extract_fillet(feature, "t3", "Round", False, ctx)
    assert ctx.tried == ["Round"]

    entry, ctx = read_slot(slot, [slot_round()])
    assert ctx.tried == ["Round"]
    assert entry["kind"] == "fillet" and "fillet_type" not in entry and "faces" not in entry
    edge_set, = entry["edge_sets"]
    assert edge_set["radius_mm"] == pytest.approx(6)
    assert near([edge["point"] for edge in edge_set["edges"]], [[22, 25, 10], [10, 25, 10]])
    way, = entry["other_ways"]
    assert way["if_shape_differs"]
    assert len(way["steps"]) == 2
    assert [row["kind"] for row in way["steps"]] == ["fillet", "fillet"]
    assert [row["edge_sets"][0]["edges"][0] for row in way["steps"]] == edge_set["edges"]
    assert all(row["edge_sets"][0]["radius_mm"] == pytest.approx(6) for row in way["steps"])
    assert not any(key.startswith("_") for key in entry)
    design, _ = box_design()
    exported = extract_design(fakes.fake_app(), design)
    exported["timeline"].append(entry)
    validate(exported)


def test_the_slot_axis_is_independent_of_side_order():
    slot = Wall(SLOT)
    for one, other in ((3, 5), (5, 3)):
        shape = full_round.shape_of(slot.faces[one], slot.faces[4], slot.faces[other], allow_slot=True)
        assert shape.radius == pytest.approx(6)
        assert shape.axis == pytest.approx([16, 25, 16])


def test_a_slot_round_may_have_two_cylindrical_halves():
    made = [slot_round(reaches=lambda way, side=side: way[1] < 0 and way[0] * side > 0)
            for side in (-1, 1)]
    entry, _ = read_slot(Wall(SLOT), made)
    assert entry["kind"] == "fillet"


def test_a_slot_with_nonparallel_walls_is_refused_even_in_a_trial():
    outline = list(SLOT)
    outline[3] = (2.4, 3)
    with pytest.raises(Unsupported, match="aren't parallel"):
        read_slot(Wall(outline), [slot_round()])


@pytest.mark.parametrize("made, why", [
    ([slot_round(radius=.5)], "differs by -1 mm in radius"),
    ([slot_round(x=1.7)], "1 mm in axis position"),
    ([slot_round(z=1.7)], "1 mm in axis position"),
    ([slot_round(inward=False)], "has no cylinder"),
    ([slot_round(reaches=lambda way: way[1] < 0 and way[0] < 0)], "has no cylinder"),
    ([], "doesn't give the faces"),
])
def test_a_slots_finished_cylinder_must_prove_the_reading(made, why):
    with pytest.raises(Unsupported, match=why):
        read_slot(Wall(SLOT), made)


def test_a_slot_cylinder_with_another_axis_direction_is_refused():
    made = slot_round()
    made.geometry.axis = pt(1, 0, 0)
    with pytest.raises(Unsupported, match="1 in axis direction"):
        read_slot(Wall(SLOT), [made])


def test_an_unreadable_slot_face_is_refused():
    def unreadable(point):
        raise RuntimeError("unreadable")

    slot = Wall(SLOT)
    slot.faces[4].evaluator.getNormalAtPoint = unreadable
    with pytest.raises(Unsupported, match="the faces it was made on can't be read"):
        read_slot(slot, [slot_round()])


def test_a_reflected_wall_end_keeps_its_full_round():
    wall = Wall([(0, 3), (-1, 3), (-1, 0), (0, 0)])
    (entry,), notes = rounded([cylinder(-.5, 2.5, .5)], **picks(
        wall, centerFace=wall.faces[0], sideOneFaces=[wall.faces[1]], sideTwoFaces=[wall.faces[3]]))
    assert entry["fillet_type"] == "full_round"
    assert "other_ways" not in entry
    assert near(entry["faces"], [[-10, 25, 15], [-5, 25, 30], [0, 25, 15]])
    assert any("only SolidCraft 0.71 and newer" in note for note in notes)


def test_the_axis_of_a_round_on_a_slanted_top():
    # The sides are 6 mm apart. The line z = 16 + 4 x / 3 moved in by 3 mm meets the middle, x = 3, at z = 15.
    wall = Wall([(0, 0), (.6, 0), (.6, 2.4), (0, 1.6)])
    for one, other in ((3, 1), (1, 3)):
        shape = full_round.shape_of(wall.faces[one], wall.faces[2], wall.faces[other])
        assert shape.radius == pytest.approx(3)
        assert shape.axis == pytest.approx([3, 25, 15])


def test_two_rounds_that_a_later_step_repeats_stay_two_rounds():
    fillet = obj("FilletFeature")
    mirror = obj("MirrorFeature", inputEntities=[fillet])
    other = obj("MirrorFeature", inputEntities=[obj("ExtrudeFeature")])
    assert full_round._is_repeated(fillet, NS(later_steps=lambda: [other, mirror]))
    assert not full_round._is_repeated(fillet, NS(later_steps=lambda: [other, fillet]))
    assert not full_round._is_repeated(fillet, NS())


def test_the_body_of_a_full_round_is_the_one_of_its_wall():
    wall = Wall()
    fillet = obj("FilletFeature", **picks(wall))
    assert used_bodies(fillet, {"kind": "fillet", "_full_round": NS(own=True)}) == [wall.body]


def read_outline(wall, trying=True, made=None, extra=(), ctx=None, suppressed=False):
    ctx = Context() if ctx is None else ctx
    ctx.trying = trying
    attrs = picks(wall)
    attrs["fullRoundFilletFaceSets"].extend(extra)
    feature = obj("FilletFeature", faces=[cylinder(.5, 2.5, .5)] if made is None else made, **attrs)
    entry = extract_fillet(feature, "t3", "Round", suppressed, ctx)
    full_round.settle(feature, entry, ctx)
    return entry


@pytest.mark.parametrize("outline", ["slanted", "split", "notch"])
def test_other_strip_outlines_are_only_trials(outline):
    wall, why = trial_strip(outline)
    with pytest.raises(Unsupported, match=why):
        read_outline(wall, trying=False)
    entry = read_outline(wall)
    assert entry["fillet_type"] == "full_round"
    assert len(entry["other_ways"][0]["steps"][0]["edge_sets"][0]["edges"]) == (3 if outline == "split" else 2)
    with pytest.raises(Unsupported, match="no cylinder"):
        read_outline(wall, made=[cylinder(.5, 2.5, .4)])


def trial_strip(outline):
    wall = Wall()
    if outline == "slanted":
        wall.ends[0].geometry.normal = pt(0, -1, .2)
        why = "a face at the end of the round isn't flat and square to it"
    elif outline == "curved_end":
        wall.ends[0].geometry.objectType = "adsk::core::Cylinder"
        why = "a face at the end of the round isn't flat and square to it"
    elif outline == "split":
        edge = wall.edges[2]
        for face in edge.faces:
            face.edges.remove(edge)
        wall.line((1, 0, 3), (1, 2, 3), *edge.faces)
        wall.line((1, 2, 3), (1, 5, 3), *edge.faces)
        why = "the face to round doesn't have exactly four straight edges"
    elif outline == "notch":
        # A rectangular indentation at the end, away from the side walls.
        edge = wall.rims[0][2]
        for face in edge.faces:
            face.edges.remove(edge)
        path = [(1, 0, 3), (.7, 0, 3), (.7, .2, 3), (.3, .2, 3), (.3, 0, 3), (0, 0, 3)]
        for a, b in zip(path, path[1:]):
            wall.line(a, b, *edge.faces)
        why = "the face to round doesn't have exactly four straight edges"
    else:
        assert outline == "curve_border"
        # Fusion can describe the intersection of the two planes with a spline.
        wall.edges[2].geometry.objectType = "adsk::core::NurbsCurve3D"
        why = "the face to round doesn't have exactly four straight edges"
    return wall, "full round fillet: " + why + ", which SolidCraft's full round needs"


@pytest.mark.parametrize("outline", ["slanted", "curved_end", "split", "notch", "curve_border"])
def test_full_round_guards_keep_their_exact_first_refusal(outline):
    wall, why = trial_strip(outline)
    ctx = Context()
    with pytest.raises(Unsupported) as refused:
        read_outline(wall, trying=False, ctx=ctx)
    assert str(refused.value) == why
    assert ctx.tried == ["Round"]

    ctx = Context()
    entry = read_outline(wall, ctx=ctx)
    assert ctx.tried == ["Round"]
    assert entry["fillet_type"] == "full_round" and near(entry["faces"], FACES)
    assert any(why in warning for warning in ctx.warnings)


@pytest.mark.parametrize("outline", ["slanted", "curved_end", "split", "notch"])
def test_a_trial_appends_successive_rounds_after_the_existing_way(outline):
    wall, _ = trial_strip(outline)
    ctx = Context()
    ctx.trying = True
    feature = obj("FilletFeature", faces=[cylinder(.5, 2.5, .5)], **picks(wall))
    entry = extract_fillet(feature, "t3", "Round", False, ctx)
    older = copy.deepcopy(entry["other_ways"])
    assert len(older) == 1
    assert older[0]["steps"][0]["edge_sets"][0]["radius_mm"] == 5
    # A second reading of these edges behind the step would give the wrong picks.
    for edge in wall.faces[2].edges:
        edge.pointOnEdge = pt(99, 99, 99)
    entry["body"] = "Body1"
    full_round.settle(feature, entry, ctx)
    assert entry["other_ways"][:-1] == older
    way = entry["other_ways"][-1]
    assert way["if_shape_differs"] and "0.0005 mm below half" in way["note"]
    assert [row["id"] for row in way["steps"]] == ["t3_under_half_1", "t3_under_half_2"]
    assert len({row["name"] for row in way["steps"]}) == 2
    for row in way["steps"]:
        assert row["kind"] == "fillet" and row["body"] == "Body1"
        assert row["suppressed"] is False and row["tangent_chain"] is False
        assert "fillet_type" not in row and "other_ways" not in row
        assert row["edge_sets"][0]["radius_mm"] == pytest.approx(4.9995)
    assert [edge["point"] for edge in way["steps"][0]["edge_sets"][0]["edges"]] == [[0, 25, 30]]
    assert [edge["point"] for edge in way["steps"][1]["edge_sets"][0]["edges"]] == (
        [[10, 10, 30], [10, 35, 30]] if outline == "split" else [[10, 25, 30]])
    design, _ = box_design()
    model = extract_design(fakes.fake_app(), design)
    model["timeline"].append(entry)
    validate(model)


def test_a_trial_with_a_spline_border_uses_only_the_existing_full_round_readings():
    wall, _ = trial_strip("curve_border")
    entry = read_outline(wall)
    assert entry["fillet_type"] == "full_round" and len(entry["other_ways"]) == 1


def test_successive_rounds_need_readable_straight_borders():
    wall, _ = trial_strip("slanted")
    del wall.edges[2].startVertex
    entry = read_outline(wall)
    assert entry["fillet_type"] == "full_round" and len(entry["other_ways"]) == 1


@pytest.mark.parametrize("outline", ["slanted", "curved_end", "curve_border"])
@pytest.mark.parametrize("made", [
    [cylinder(.5, 2.5, .4)],
    [cylinder(.6, 2.5, .5)],
    [cylinder(.5, 2.5, .5, lambda way: way[0] < 0 < way[1])],
    [],
])
def test_trial_readings_need_the_finished_cylinder_before_appending_any_way(outline, made):
    wall, _ = trial_strip(outline)
    ctx = Context()
    ctx.trying = True
    feature = obj("FilletFeature", faces=made, **picks(wall))
    entry = extract_fillet(feature, "t3", "Round", False, ctx)
    older = copy.deepcopy(entry["other_ways"])
    with pytest.raises(Unsupported):
        full_round.settle(feature, entry, ctx)
    assert entry["other_ways"] == older


def test_successive_rounds_never_use_a_zero_or_negative_radius():
    wall = Wall([(0, 0), (.0001, 0), (.0001, 3), (0, 3)])
    wall.ends[0].geometry.normal = pt(0, -1, .2)
    entry = read_outline(wall, made=[cylinder(.00005, 2.99995, .00005)])
    assert entry["fillet_type"] == "full_round" and len(entry["other_ways"]) == 1


@pytest.mark.parametrize("suppressed, linked, why", [
    (True, False, "the step is suppressed"),
    (False, True, "a linked design can only be read at its end"),
])
def test_a_suppressed_or_linked_outline_is_never_tried(suppressed, linked, why):
    wall, _ = trial_strip("slanted")
    ctx = Context()
    ctx.read_only = linked
    with pytest.raises(Unsupported, match=why):
        read_outline(wall, ctx=ctx, suppressed=suppressed)
    assert ctx.tried == []


@pytest.mark.parametrize("change", ["missing_side", "curved_side", "curved_wall", "same_way"])
def test_trial_outlines_still_need_flat_opposed_sides_and_shared_edges(change):
    wall, _ = trial_strip("slanted")
    if change == "missing_side":
        wall.faces[2].edges.remove(wall.edges[3])
    elif change == "curved_side":
        wall.faces[3].geometry.objectType = "adsk::core::Cylinder"
    elif change == "curved_wall":
        wall.faces[2].geometry.objectType = "adsk::core::Cylinder"
    else:
        wall.faces[3].geometry.normal = pt(1, 0, 0)
        wall.faces[3].evaluator = wall.faces[1].evaluator
    ctx = Context()
    with pytest.raises(Unsupported):
        read_outline(wall, ctx=ctx)
    assert ctx.tried == []


def test_relaxing_the_outline_never_offers_a_full_round_of_a_slot():
    slot = Wall(SLOT)
    slot.ends[0].geometry.objectType = "adsk::core::Cylinder"
    row = read_slot(slot, [slot_round()])
    assert "full_round" not in str(row)  # its two edges are rounded instead, as in the trials before


def test_trial_still_refuses_nonparallel_walls():
    with pytest.raises(Unsupported, match="aren't parallel"):
        read_outline(Wall([(0, 0), (1.2, 0), (1, 3), (0, 3)]))


def test_every_strip_in_a_trial_must_be_readable():
    wall = Wall()
    wall.ends[0].geometry.normal = pt(0, -1, .2)
    bad = Wall([(0, 0), (1.2, 0), (1, 3), (0, 3)])
    with pytest.raises(Unsupported, match="aren't parallel"):
        read_outline(wall, extra=picks(bad)["fullRoundFilletFaceSets"])
