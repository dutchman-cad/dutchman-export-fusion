"""A cut's separate lumps are read just after its step, never from a later body."""

import pytest

import fakes
from fakes import NS, obj
from extract import extract_design, features
from test_extract import validate
from test_unread import Refusing, design_with


def combine(operation=1, count=2):
    target = obj("BRepBody", name="Body1", lumps=NS(count=count))
    tool = obj("BRepBody", name="Tool")
    return obj("CombineFeature", targetBody=target, bodies=[target], toolBodies=[tool], operation=operation, isKeepToolBodies=False)


@pytest.mark.parametrize("operation", [1, 2])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_a_combine_records_only_multiple_lumps_after_its_step(operation, count):
    feature = combine(operation, count)
    target = fakes.fake_body("Body1", 6, 20, (2, 1, .5))
    design = design_with(feature, [target], [target])

    class TimedCombine:
        def __getattr__(self, key):
            if key == "bodies":
                assert design.timeline.markerPosition == 3
                return [obj("BRepBody", name="Body1", lumps=NS(count=count))]
            if key == "targetBody":
                assert design.timeline.markerPosition == 2
                return obj("BRepBody", name="Body1", lumps=NS(count=1))
            return getattr(feature, key)
    design.timeline.item(2).entity = TimedCombine()
    model = extract_design(fakes.fake_app(), design)
    row = model["timeline"][-1]
    expected = {"id": "t3", "name": "Lost1", "kind": "combine", "suppressed": False,
                "target": "Body1", "tools": ["Tool"], "operation": "cut" if operation == 1 else "intersect",
                "keep_tools": False}
    if count > 1:
        expected["lump_count"] = count
    assert row == expected
    validate(model)


@pytest.mark.parametrize("refuses", ["bodies", "lumps", "count"])
def test_a_failed_optional_read_leaves_a_combine_unchanged(refuses):
    feature = combine()
    entry = features.extract_combine(feature, "t1", "Cut1", False, NS())
    entry.pop("_combine_pieces")
    expected = dict(entry)
    if refuses == "count":
        feature.targetBody.lumps = Refusing(feature.targetBody.lumps, "count")
    elif refuses == "lumps":
        feature.bodies = [Refusing(feature.targetBody, "lumps")]
    else:
        feature = Refusing(feature, "bodies")
    features.settle_combine(feature, entry)
    assert entry == expected


@pytest.mark.parametrize("options, operation, suppressed", [({}, 0, False), ({}, 1, True),
                                                            ({"read_only": True}, 1, False)])
def test_joins_suppressed_and_read_only_combines_have_no_new_reading(options, operation, suppressed):
    row = features.extract_combine(combine(operation), "t1", "Cut1", suppressed, NS(**options))
    assert "_combine_pieces" not in row and "lump_count" not in row


@pytest.mark.parametrize("bodies", [[], [NS(name="Another")], [NS(name="Body1"), NS(name="Body1")]])
def test_an_unmatched_target_in_the_results_keeps_the_older_row(bodies):
    feature = combine()
    row = features.extract_combine(feature, "t1", "Cut1", False, NS())
    row.pop("_combine_pieces")
    expected = dict(row)
    feature.bodies = bodies
    features.settle_combine(feature, row)
    assert row == expected


@pytest.mark.parametrize("count, operation", [(1, "cut"), (2.5, "cut"), (2, "join")])
def test_the_schema_refuses_a_lump_count_for_one_piece_or_a_join(count, operation):
    import json
    from test_extract import SCHEMA_PATH
    jsonschema = pytest.importorskip("jsonschema")
    with open(SCHEMA_PATH, encoding="utf-8") as file:
        schema = json.load(file)["$defs"]["combine"]
    row = {"kind": "combine", "target": "Plate", "tools": ["Tool"], "keep_tools": False,
           "operation": operation, "lump_count": count}
    assert not jsonschema.Draft202012Validator(schema).is_valid(row)


@pytest.mark.parametrize("missing", ["uncut_first", "keep_name_at", "plane", "result_bodies"])
def test_the_schema_requires_the_fields_of_a_separate_piece_split(missing):
    import json
    from test_extract import SCHEMA_PATH
    jsonschema = pytest.importorskip("jsonschema")
    with open(SCHEMA_PATH, encoding="utf-8") as file:
        schema = json.load(file)["$defs"]["split"]
    row = {"kind": "split", "uncut_body": "C", "uncut_first": True, "body": "Plate",
           "keep_name_at": [10, 10, 10], "plane": {}, "result_bodies": []}
    validator = jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(row)
    del row[missing]
    assert not validator.is_valid(row)
