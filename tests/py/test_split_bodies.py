"""The bodies a split works on, which Fusion gives only just before the step."""

import fakes
from extract import extract_design
from fakes import NS, obj, pt
from test_extract import box_design, validate


class Split(NS):
    """A split whose bodies are read as in Fusion: the split ones before it, the pieces after it."""
    objectType, entityToken = "adsk::fusion::SplitBodyFeature", "split"

    @property
    def splitBodies(self):
        if self.design.timeline.markerPosition != 2:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        return self.before

    @property
    def bodies(self):
        return self.after if self.design.timeline.markerPosition > 2 else []


def split_model(*names):
    plane = obj("ConstructionPlane", geometry=obj("Plane", origin=pt(2, 0, 0), normal=pt(1, 0, 0)))
    pieces = []
    for name in ("Body1", "Body2"):
        piece = fakes.fake_body(name, 6.0, 25.0, (1, 1.5, .5))
        piece.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(2, 3, 1))
        pieces.append(piece)
    step = Split(splittingTool=plane, before=[NS(name=name) for name in names], after=pieces)
    design, _ = box_design([fakes.timeline_object(step, "Split1")])
    step.design = design
    return extract_design(fakes.fake_app(), design)


def test_the_split_body_is_read_just_before_the_step():
    model = split_model("Body1")
    row = model["timeline"][-1]
    assert (row["kind"], row["body"]) == ("split", "Body1")
    assert [body["name"] for body in row["result_bodies"]] == ["Body1", "Body2"]
    validate(model)


def test_a_split_of_two_bodies_is_refused_by_name():
    model = split_model("Body1", "Lid")
    assert "Split1" in " ".join(model["warnings"])
    assert any("split of 2 bodies at once (Body1, Lid): only a split of one body can be exported" in note
               for note in model["warnings"])
    assert not any(row["kind"] == "split" for row in model["timeline"])
