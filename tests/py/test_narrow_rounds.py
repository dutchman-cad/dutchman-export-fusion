"""Only proven straight wall ridges get additional, checked readings."""

import copy
import math

import pytest

import fakes
from extract import narrow_rounds, versions
from extract.common import Context
from extract.features import extract_fillet
from extract.model import _extract_part
from fakes import NS, obj, pt
from test_extract import box_design, validate
from test_fillet_faces import fusion  # noqa: F401
from test_rule_fillet import LONG, Wall, cylinder, edge_set, halves, rounded


def ridge_result(wall, radii=(.6, .6)):
    a, b = radii
    centers, ridge = narrow_rounds._intersection(1, radii)
    faces = [cylinder(c[0], 3 + c[1], radius,
                      lambda way: way[1] >= 0) for c, radius in zip(centers, radii)]
    edge = wall.line((ridge[0], 0, 3 + ridge[1]), (ridge[0], LONG, 3 + ridge[1]), *faces)
    return faces, edge


def feature(wall, radii=(.6, .6), free=()):
    return obj("FilletFeature", edgeSets=[edge_set(radii[0], wall.edges[3]),
                                         edge_set(radii[1], wall.edges[2]), *free])


def read(fillet, faces, trying=True):
    ctx = Context()
    ctx.trying = trying
    entry = extract_fillet(fillet, "t3", "Round", False, ctx)
    before = copy.deepcopy({key: value for key, value in entry.items() if not key.startswith("_")})
    if "_narrow_rounds" in entry:
        narrow_rounds.settle(NS(faces=faces), entry, ctx)
    return entry, before, ctx


def last_way(entry):
    return entry["other_ways"][-1]["steps"]


@pytest.mark.parametrize("radii", [(.6, .6), (.7, .5)])
def test_a_ridge_is_two_exact_arcs_cut_only_to_the_original_ends(radii):
    wall = Wall()
    faces, ridge = ridge_result(wall, radii)
    entry, before, ctx = read(feature(wall, radii), faces)
    assert ctx.tried == ["Round"] and ctx.narrow_round_ways
    assert entry["edge_sets"] == before["edge_sets"]
    assert entry["other_ways"][:-1] == before.get("other_ways", [])
    sketch, cut = last_way(entry)
    assert [arc["radius_mm"] for arc in sketch["arcs"]] == [10 * r for r in radii]
    assert all(-90 < arc["sweep_deg"] < 0 for arc in sketch["arcs"])
    assert sketch["arcs"][0]["end"] == sketch["arcs"][1]["start"]
    assert cut["extent"] == {"type": "distance", "distance_mm": 50, "direction": "negative"}
    assert cut["targets"] == ["Body1"] and cut["operation"] == "cut"
    assert cut["sketch"] == sketch["id"]
    assert sketch["plane"] == {"origin": [0, 0, 30], "x_dir": [1, 0, 0], "y_dir": [0, 0, 1]}
    for arc in sketch["arcs"]:
        for p in (arc["start"], arc["end"]):
            assert math.dist(p, arc["center"]) == pytest.approx(arc["radius_mm"])
    # Exercise the public schema, including sketches inside other_ways.
    design = box_design([])[0]
    model = _extract_part(fakes.fake_app(), design)
    model["timeline"].append(entry)
    validate(model)


def test_the_first_reading_keeps_its_ordinary_fillet_and_existing_ways():
    wall = Wall()
    faces, _ = ridge_result(wall)
    entry, before, ctx = read(feature(wall), faces, trying=False)
    assert entry == before
    assert ctx.tried == ["Round"] and not ctx.narrow_round_ways


def test_two_free_edges_keep_their_own_radii_and_points():
    wall = Wall()
    faces, _ = ridge_result(wall, (.7, .5))
    entry, _, _ = read(feature(wall, (.7, .5), [edge_set(.1, wall.edges[0]), edge_set(.2, wall.edges[1])]), faces)
    sketch, cut, free = last_way(entry)
    assert free["kind"] == "fillet" and free["tangent_chain"] is False
    assert free["edge_sets"] == [
        {"radius_mm": 1, "edges": [{"point": [0, 25, 0]}]},
        {"radius_mm": 2, "edges": [{"point": [10, 25, 0]}]}]
    assert [s["id"] for s in (sketch, cut, free)] == ["t3_wall1_profile", "t3_wall1", "t3_free"]
    assert entry["id"] == "t3" and entry["name"] == "Round"


def test_exact_half_width_rounds_keep_the_existing_full_round_and_its_proof():
    wall = Wall()
    (entry,), notes = rounded(halves(.5, 2.5, .5), edgeSets=[edge_set(.5, wall.edges[3], wall.edges[2])])
    assert entry["fillet_type"] == "full_round"
    assert "_narrow_rounds" not in entry
    assert any("use up the whole wall" in note for note in notes)


def test_the_trial_full_round_candidate_needs_the_finished_cylinder():
    wall = Wall()
    # Exercise the new alternative independently of the existing equal-radius replacement.
    es = edge_set(.5, wall.edges[3], wall.edges[2])
    separate = [(es, {"edge_sets": [{"radius_mm": 5, "edges": []}]})]
    for faces, shown in ((halves(.5, 2.5, .5), True), (halves(.5, 2.4, .5), False)):
        ctx = Context()
        ctx.trying = True
        entry = {"id": "t3", "name": "Round", "kind": "fillet", "suppressed": False}
        narrow_rounds.prepare(NS(), separate, entry, ctx)
        narrow_rounds.settle(NS(faces=faces), entry, ctx)
        assert bool(entry.get("other_ways")) is shown
        if shown:
            assert last_way(entry)[0]["fillet_type"] == "full_round"


@pytest.mark.parametrize("change", ["taper", "curve", "end_plane", "different_ends", "corner"])
def test_other_shapes_get_no_new_way(change):
    wall = Wall([(0, 0), (1.2, 0), (1, 3), (0, 3)]) if change == "taper" else Wall()
    faces, _ = ridge_result(wall)
    extra = []
    if change == "curve":
        wall.edges[3].geometry = obj("Arc3D")
    if change == "end_plane":
        wall.ends[1].geometry.normal = pt(0, 1, .1)
    if change == "different_ends":
        wall.edges[2].endVertex.geometry = pt(1, LONG - .1, 3)
    if change == "corner":
        extra = [edge_set(.1, wall.rims[0][2])]
    entry, before, ctx = read(feature(wall, free=extra), faces)
    assert entry == before and not ctx.narrow_round_ways


@pytest.mark.parametrize("change", ["no_faces", "no_ridge", "short_ridge", "wrong_axis", "inward", "blend"])
def test_cylinders_alone_or_another_finished_shape_do_not_prove_the_ridge(change):
    wall = Wall()
    faces, edge = ridge_result(wall)
    if change == "no_faces":
        faces = []
    elif change == "no_ridge":
        faces[0].edges = []
    elif change == "short_ridge":
        edge.endVertex.geometry.y -= .1
    elif change == "wrong_axis":
        faces[1].geometry.origin.x += .01
    elif change == "inward":
        faces[1].evaluator.getNormalAtPoint = lambda p: (True, pt(0, 0, -1))
    elif change == "blend":
        edge.faces = [faces[0], obj("BRepFace")]
    entry, before, ctx = read(feature(wall), faces)
    assert entry == before and not ctx.narrow_round_ways


def test_unreadable_fusion_geometry_leaves_the_existing_reading():
    class Broken(NS):
        @property
        def edges(self):
            raise RuntimeError("unreadable")
    wall = Wall()
    faces, _ = ridge_result(wall)
    faces[0] = Broken(geometry=faces[0].geometry, evaluator=faces[0].evaluator)
    entry, before, ctx = read(feature(wall), faces)
    assert entry == before and not ctx.narrow_round_ways


def test_later_picks_keep_the_same_world_point_on_the_ridge_or_its_face():
    wall = Wall()
    faces, ridge = ridge_result(wall, (.7, .5))
    entry, _, _ = read(feature(wall, (.7, .5)), faces)
    sketch, _ = last_way(entry)
    arc = sketch["arcs"][0]
    world = [o + arc["end"][0] * x + arc["end"][1] * y + 25 * z
             for o, x, y, z in zip(sketch["plane"]["origin"], sketch["plane"]["x_dir"],
                                    sketch["plane"]["y_dir"], (0, 1, 0))]
    assert world == pytest.approx([ridge.pointOnEdge.x * 10, 25, ridge.pointOnEdge.z * 10])
    # This establishes the picked point's position; actual downstream selection needs a build.


@pytest.mark.parametrize("enabled, wanted", [(False, False), (True, True)])
def test_a_trial_with_the_same_step_count_is_kept_only_for_a_proven_new_way(enabled, wanted):
    row = {"id": "t3", "name": "Round", "kind": "fillet", "suppressed": False}
    ctx = Context()
    ctx.step_places = {"t3": 3}
    part = {"timeline": [row], "warnings": []}
    first = NS(shapes={}, took=1, ctx=ctx, said=[])

    def read_again(reading):
        reading.ctx = NS(step_places={"t3": 3}, tried=["Round"])
        if enabled:
            reading.ctx.narrow_round_ways = True
        return {"timeline": [{**row, "other_ways": [{"steps": [row]}]}], "warnings": []}

    versions._read_trial(NS(part=part, first=first, read=read_again, name="Part"), NS(used=0))
    assert ("trial" in part) is wanted


def test_the_timeline_reads_finished_faces_and_keeps_a_later_edge_pick():
    wall = Wall()
    faces, ridge = ridge_result(wall, (.7, .5))
    holder = []

    class Fillet(NS):
        @property
        def faces(self):
            # The result isn't available until after the first round.
            return faces if holder[0].timeline.markerPosition == 3 else []

    fillet = Fillet(objectType="adsk::fusion::FilletFeature", edgeSets=feature(wall, (.7, .5)).edgeSets)
    later = obj("FilletFeature", edgeSets=[edge_set(.05, ridge)])
    design = box_design([fakes.timeline_object(fillet, "Round"), fakes.timeline_object(later, "Later")])[0]
    holder.append(design)
    plain = versions.Reading()
    original = _extract_part(fakes.fake_app(), design, reading=plain)
    trial = versions.Reading(trying=True)
    model = _extract_part(fakes.fake_app(), design, reading=trial)
    validate(original)
    validate(model)
    assert plain.ctx.tried == trial.ctx.tried == ["Round"]
    first, second = model["timeline"][-2:]
    assert first["id"] == original["timeline"][-2]["id"]
    assert first["other_ways"][:-1] == original["timeline"][-2].get("other_ways", [])
    assert second["edge_sets"] == original["timeline"][-1]["edge_sets"]
    assert second["edge_sets"][0]["edges"][0]["point"] == pytest.approx(
        [ridge.pointOnEdge.x * 10, ridge.pointOnEdge.y * 10, ridge.pointOnEdge.z * 10])
    assert not any(key.startswith("_") for row in model["timeline"] for key in row)


def test_a_trial_full_round_with_unequal_input_radii_is_only_an_alternative():
    wall = Wall()
    faces = halves(.5, 2.5, .5)
    entry, before, ctx = read(feature(wall, (.7, .3)), faces)
    assert ctx.narrow_round_ways
    assert entry["edge_sets"] == before["edge_sets"]
    assert last_way(entry)[0]["fillet_type"] == "full_round"
    # If the actual result instead follows those unequal input radii, no full round fits it.
    entry, before, ctx = read(feature(wall, (.7, .3)), halves(.7, 2.3, .7))
    assert entry == before and not ctx.narrow_round_ways
