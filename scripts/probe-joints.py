"""Fusion probe: what does Fusion state for joints, motion links, contact sets, and tangent relationships?

Set OUTPUT below, open a made-up design with the joints to look at, and run this from Fusion's
Scripts and Add-Ins dialog. It only reads: it changes, moves, saves, and shows nothing. It writes one
text file, `joints.txt`, with

1. the members of the classes whose names the exporter only assumes, and the numbers of their enums;
2. every joint of the open design: its directions, vectors, values, offsets, health, and lock, with
   the place of both parts, so that each vector can be compared in the space of each of them;
3. every motion link, contact set, and tangent relationship, with everything it states.

Useful designs: a hinge about X with an offset; a hinge with a tilt across its axis; a hinge on a
flipped joint origin; a slider along X with an angle; a pin-slot joint along X and one along Y; a ball
joint with one limit, turned; a planar joint whose primary slide is Y; a locked joint; a failed one;
two hinges linked so that 90 degrees of the first are 30 degrees of the second, once reversed; and
one of these inside a component that is placed twice and turned.
"""
import os
import traceback

import adsk.core
import adsk.fusion

OUTPUT = ""  # an existing folder

CLASSES = ("Joint", "AsBuiltJoint", "JointOrigin", "RevoluteJointMotion", "SliderJointMotion",
           "CylindricalJointMotion", "PinSlotJointMotion", "PlanarJointMotion", "BallJointMotion",
           "JointLimits", "MotionLink", "MotionLinks", "ContactSet", "ContactSets", "TangentRelationship",
           "TangentRelationships")
ENUMS = ("JointDirections", "JointTypes", "FeatureHealthStates")


def members(thing):
    return [name for name in dir(thing) if not name.startswith("_") and name not in ("this", "thisown", "cast")]


def shown(value):
    """A value as text: numbers, points, vectors, matrices, and the names of objects."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return repr(value)
    if hasattr(value, "asArray"):
        return str([round(v, 9) for v in value.asArray()])
    if hasattr(value, "value"):
        return f"value {value.value!r}"
    name = getattr(value, "fullPathName", None) or getattr(value, "name", None)
    return f"{type(value).__name__}" + (f" {name!r}" if name else "")


def state(thing, say, indent, nested=()):
    for name in members(thing):
        try:
            value = getattr(thing, name)
        except Exception as exc:
            say(f"{indent}{name}: raises {str(exc).strip()[:120]}")
            continue
        if callable(value):
            continue
        say(f"{indent}{name}: {shown(value)}")
        if value is not None and name in nested:
            state(value, say, indent + "  ", nested)


NESTED = ("jointMotion", "geometry", "geometryOrOriginOne", "geometryOrOriginTwo", "rotationLimits", "slideLimits",
          "primarySlideLimits", "secondarySlideLimits", "rollLimits", "pitchLimits", "yawLimits", "timelineObject")


def every(owner, collection):
    try:
        found = getattr(owner, collection)
        return [found.item(i) for i in range(found.count)]
    except Exception:
        return []


def run(context):
    if not os.path.isdir(OUTPUT):
        return
    with open(os.path.join(OUTPUT, "joints.txt"), "w", encoding="utf-8") as out:
        def say(text):
            out.write(text + "\n")
        try:
            for name in CLASSES:
                found = getattr(adsk.fusion, name, None)
                say(f"{name}: " + ("no such class" if found is None else ", ".join(members(found))))
            for name in ENUMS:
                found = getattr(adsk.fusion, name, None)
                say(f"{name}: " + ("no such enum" if found is None else ", ".join(
                    f"{member}={getattr(found, member)}" for member in members(found))))
            design = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
            if design is None:
                say("no design is open")
                return
            say(f"members of Design: {', '.join(members(adsk.fusion.Design))}")
            say(f"members of Component: {', '.join(members(adsk.fusion.Component))}")
            for occurrence in every(design.rootComponent, "allOccurrences"):
                say(f"occurrence {occurrence.fullPathName}: {shown(occurrence.transform2)}")
            for component in every(design, "allComponents"):
                for collection in ("joints", "asBuiltJoints", "jointOrigins", "motionLinks", "tangentRelationships"):
                    for item in every(component, collection):
                        say(f"\n{component.name}: {collection}: {getattr(item, 'name', '')}")
                        state(item, say, "  ", NESTED)
            for item in every(design, "contactSets"):
                say(f"\ncontactSets: {getattr(item, 'name', '')}")
                state(item, say, "  ")
            timeline = design.timeline
            for index in range(timeline.count):
                item = timeline.item(index)
                try:
                    say(f"timeline {item.name}: {item.entity.objectType}, health {item.healthState}")
                except Exception as exc:
                    say(f"timeline {item.name}: raises {str(exc).strip()[:120]}")
        except Exception:
            say(traceback.format_exc())
