"""The corners of a thickened surface, where its faces meet."""

import fakes
from extract import extract_design
from fakes import obj, pt
from test_extract import box_design, validate


def last(step, name):
    design, _ = box_design([fakes.timeline_object(step, name)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][-1]


def surface(faces):
    body = obj("BRepBody", name="Surface1", isSolid=False)
    body.faces = [obj("BRepFace", body=body, pointOnFace=pt(0, 0, 0)) for _ in range(faces)]
    return body


def thicken(rounded, picks):
    return last(obj("ThickenFeature", inputFaces=picks, thickness=fakes.param(.2), isSymmetric=False, operation=3,
                    thickenType=rounded), "Thicken1")


def test_rounded_corners_of_a_thicken_are_refused_where_faces_meet():
    entry = thicken(1, [surface(2)])
    assert entry["kind"] == "unsupported" and "ThickenFeature with rounded corners" in entry["reason"]
    assert thicken(0, [surface(2)])["kind"] == "thicken"
    assert thicken(1, [surface(1)])["kind"] == "thicken"
    assert thicken(1, surface(1).faces)["kind"] == "thicken"
