"""Bodies that a step copies to another place, or takes from one component to another."""

import pytest

import fakes
from extract import extract_design, placed_copies
from extract.common import Context
from extract.features import Unsupported
from fakes import NS, obj, pt
from test_extract import box_design, validate

STAYS = fakes.shift(0)
# A quarter turn about z, and then 9 cm along x.
TURNED = fakes.matrix([[0, -1, 0, 9], [1, 0, 0, 0], [0, 0, 1, 0]])


def there(matrix, point):
    return [sum(matrix.getCell(r, c) * point[c] for c in range(3)) + matrix.getCell(r, 3) for r in range(3)]


def solid(name, at=STAYS, size=(4, 3, 1), solid=True):
    """A box with one corner at the origin, put where `at` moves it."""
    w, d, h = size
    faces = [(w * d, (w / 2, d / 2, z)) for z in (0, h)]
    faces += [(w * h, (w / 2, y, h / 2)) for y in (0, d)] + [(d * h, (x, d / 2, h / 2)) for x in (0, w)]
    return obj("BRepBody", name=name, isSolid=solid,
               faces=[fakes.face("Plane", area, there(at, center)) for area, center in faces],
               physicalProperties=NS(volume=w * d * h, area=2 * (w * d + w * h + d * h),
                                     centerOfMass=pt(*there(at, (w / 2, d / 2, h / 2)))))


class Present:
    """The bodies of a component, by where the timeline stands: a step makes one at each position."""

    def __init__(self, design, stages):
        self.design, self.stages = design, stages

    def __iter__(self):
        return iter(self.stages[min(self.design.timeline.markerPosition, len(self.stages) - 1)])


def part(feature, before, after):
    """The 40 x 30 x 10 mm box Body1, and then one step that turns the bodies `before` into `after`."""
    design, _ = box_design()
    component = design.allComponents[0]
    component.name = "Block"
    feature.parentComponent = component
    entries = [design.timeline.item(0), design.timeline.item(1), fakes.timeline_object(feature, "Step1")]
    entries[1].entity.bodies = [before[0]]
    design.timeline = fakes.Timeline(entries)
    component.bRepBodies = Present(design, [[], [], before, after])
    return design


def last(design):
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][-1]


def copying(matrix, bodies):
    return obj("MoveFeature", isCopy=True, inputEntities=bodies, definition=NS(transform=matrix))


@pytest.mark.parametrize("matrix, column", [(fakes.shift(6, 0, 2), [60, 0, 20]), (TURNED, [90, 0, 0])],
                         ids=["shifted", "turned"])
def test_a_copying_move_keeps_its_matrix_and_names_the_copy(matrix, column):
    source = solid("Body1")
    row = last(part(copying(matrix, [source]), [source], [source, solid("Body2", matrix)]))
    assert (row["kind"], row["copy"], row["bodies"], row["body_names"]) == ("move", True, ["Body1"], ["Body2"])
    assert [line[3] for line in row["matrix"][:3]] == column
    assert not any(key.startswith("_") for key in row)


@pytest.mark.parametrize("after, reason", [
    ([solid("Body1")], "from 1 to 1"),
    ([solid("Body1"), solid("Body2", fakes.shift(5))], "no new body has the faces of Body1"),
    ([solid("Body1"), solid("Body2", fakes.shift(6), (4, 3, 2))], "no new body has the faces of Body1"),
    ([solid("Body1", fakes.shift(1)), solid("Body2", fakes.shift(6))], "Body1, which it copies, isn't the same"),
    ([solid("Body2", fakes.shift(6)), solid("Body3")], "from 1 to 2"),
], ids=["none made", "elsewhere", "another shape", "source moved", "source gone"])
def test_a_copy_that_the_faces_do_not_show_is_refused(after, reason):
    source = solid("Body1")
    row = last(part(copying(fakes.shift(6), [source]), [source], after))
    assert row["kind"] == "unsupported" and reason in row["reason"], row


def settled(sources, new, matrix=None):
    """The names that a copying move of `sources` gets. Fusion lists the new bodies in any order."""
    matrix = matrix or fakes.shift(0, 9)
    component = NS(name="Block", bRepBodies=list(sources))
    entry = dict(id="t1", name="Move1", kind="move", suppressed=False, bodies=[body.name for body in sources],
                 matrix=[[matrix.getCell(r, c) * (10 if c == 3 else 1) for c in range(4)] for r in range(4)])
    ctx = Context()
    entry = placed_copies.note_copy(NS(parentComponent=component), entry, ctx)
    component.bRepBodies = [*new, *sources]
    placed_copies.settle_copy(entry, entry.pop("_copied"), ctx)
    return entry["body_names"], ctx


def test_the_copies_of_several_bodies_are_named_in_the_order_of_their_sources():
    sources = [solid("Long", size=(8, 1, 1)), solid("Flat", fakes.shift(20), (4, 4, 1))]
    new = [solid("Body7", fakes.shift(20, 9), (4, 4, 1)), solid("Body8", fakes.shift(0, 9), (8, 1, 1))]
    names, ctx = settled(sources, new)
    assert names == ["Body8", "Body7"]
    assert ctx.body_copies is None


def test_copies_of_two_equal_bodies_in_one_place_are_not_told_apart():
    with pytest.raises(Unsupported, match="more than one new body fits"):
        settled([solid("A"), solid("B")], [solid("C", fakes.shift(0, 9)), solid("D", fakes.shift(0, 9))])


def test_a_copy_in_place_makes_later_points_ambiguous_as_a_paste_does():
    names, ctx = settled([solid("A")], [solid("B")], STAYS)
    assert (names, ctx.body_copies) == (["B"], "same component")


def test_a_linked_design_shows_no_copies():
    ctx = Context()
    ctx.read_only = True
    with pytest.raises(Unsupported, match="linked design's timeline isn't rolled"):
        placed_copies.note_copy(NS(), dict(bodies=["A"]), ctx)


def test_a_copy_of_a_component_is_refused():
    row = last(part(copying(STAYS, [obj("Occurrence", name="Pin:1")]), [solid("Body1")], [solid("Body1")]))
    assert row["kind"] == "unsupported" and "only bodies can be copied, and it copies Occurrence" in row["reason"]


def test_a_cut_and_paste_in_one_component_renames_the_body():
    row = last(part(obj("CutPasteBody"), [solid("Body1")], [solid("Body2")]))
    assert (row["kind"], row["body"], row["body_name"]) == ("rename_body", "Body1", "Body2")


def test_a_cut_and_paste_that_keeps_the_name_changes_nothing():
    assert last(part(obj("CutPasteBody"), [solid("Body1")], [solid("Body1")]))["kind"] == "empty_base"


def test_a_body_that_leaves_the_component_is_removed_there():
    row = last(part(obj("CutPasteBody"), [solid("Body1")], []))
    assert (row["kind"], row["bodies"]) == ("remove", ["Body1"])


def cut(before, after, ctx=None, source=None):
    """The settled rows of a cut and paste as the component Block sees it."""
    component = NS(name="Block", bRepBodies=before)
    feature = obj("CutPasteBody", parentComponent=component, sourceBody=[source] if source else [])
    ctx = ctx or Context()
    entry = placed_copies.read_cut(feature, "t1", "CutPasteBody1", False, ctx)
    component.bRepBodies = after
    return placed_copies.settle_cut(feature, entry, entry.pop("_cut_paste"), ctx)


@pytest.mark.parametrize("before, after, reason", [
    ([solid("A")], [solid("B", fakes.shift(1))], "their faces don't show which is which"),
    ([solid("A")], [solid("A", fakes.shift(1))], "component Block has a changed body after it: A"),
    ([solid("A"), solid("B")], [solid("C"), solid("D")], "their faces don't show which is which"),
    ([solid("A"), solid("B", fakes.shift(9))], [solid("C")], "their faces don't show which is which"),
    ([], [solid("C", solid=False)], "came from another component to component Block with surface geometry"),
])
def test_a_cut_and_paste_that_the_bodies_do_not_show_is_refused(before, after, reason):
    with pytest.raises(Unsupported, match=reason):
        cut(before, after)


def test_two_bodies_cut_and_pasted_at_once_are_renamed_one_by_one():
    ctx = Context()
    row = cut([solid("A"), solid("B", fakes.shift(9))], [solid("D", fakes.shift(9)), solid("C")], ctx)
    rows = [row, *row["_more_steps"]]
    assert [(each["body"], each["body_name"]) for each in rows] == [("B", "D"), ("A", "C")]
    assert placed_copies.taken(row) == ["B", "A"]


def test_a_body_from_another_component_is_stored_and_both_components_are_named(monkeypatch):
    def store(feature, tid, name, suppressed, ctx):
        return dict(id=tid, name=name, kind="base_step", suppressed=suppressed,
                    step_bodies=[dict(name=body.name, step_text="#1=MANIFOLD_SOLID_BREP('',#2);")
                                 for body in feature.bodies])
    monkeypatch.setattr(placed_copies, "extract_base", store)
    ctx = Context()
    source = NS(parentComponent=NS(name="Lid"))
    row = cut([solid("A")], [solid("A"), solid("B", fakes.shift(1))], ctx, source)
    assert row["kind"] == "base_step" and [body["name"] for body in row["step_bodies"]] == ["B"]
    assert ctx.warnings == ["Info: CutPasteBody1: component Block gets B from Lid, as stored geometry"]
    assert ctx.body_copies == "other component"


def test_a_suppressed_cut_and_paste_does_nothing():
    row = placed_copies.read_cut(NS(), "t1", "CutPasteBody1", True, Context())
    assert row == dict(id="t1", name="CutPasteBody1", kind="empty_base", suppressed=True)


def test_pasted_surfaces_name_every_body_and_both_components():
    source = NS(parentComponent=NS(name="Source"))
    with pytest.raises(Unsupported) as caught:
        cut([], [solid("A", solid=False), solid("B", solid=False)], source=source)
    assert str(caught.value) == ("a cut and pasted body: A, B came from Source to component Block "
                                 "with surface geometry; only solids can be stored")
