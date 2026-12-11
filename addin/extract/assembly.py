"""Assembly inventory. Matrices retain Fusion's row-major, parent-local layout."""
import math
from .common import items, token, type_name


def matrix_mm(matrix):
    values = [float(v) for v in matrix.asArray()]
    if len(values) != 16 or not all(math.isfinite(v) for v in values):
        raise ValueError("occurrence transform is not a finite 4x4 matrix")
    if any(abs(values[i] - v) > 1e-9 for i, v in zip((12, 13, 14, 15), (0, 0, 0, 1))):
        raise ValueError("occurrence transform is not affine row-major")
    for i in (3, 7, 11):
        values[i] *= 10.0
    return values


def extract_assembly(design, ctx):
    """Capture every placement, including repeated and embedded linked components.

    This inventory is deliberately separate from geometry: consumers must refuse it
    until they can preserve both placement identity and assembly relationships.
    """
    root = getattr(design, "rootComponent", None)
    components, occurrences, joints = [], [], []
    ids = {}
    native_components = [root]

    def component_id(component):
        key = token(component)
        if key not in ids:
            ids[key] = f"c{len(ids) + 1}"
            native_components.append(component)
            components.append({"id": ids[key], "name": str(component.name)})
        return ids[key]

    def walk(component, parent, ancestry):
        key = token(component)
        if key in ancestry:
            raise ValueError(f"{component.name}: cyclic component hierarchy")
        ancestry = ancestry | {key}
        for occurrence in items(getattr(component, "occurrences", None)):
            oid = f"o{len(occurrences) + 1}"
            row = {"id": oid, "name": str(occurrence.name), "parent": parent,
                   "visible": bool(occurrence.isLightBulbOn),
                   "suppressed": bool(getattr(occurrence, "isSuppressed", False)),
                   "grounded": bool(occurrence.isGrounded),
                   "linked": bool(getattr(occurrence, "isReferencedComponent", False))}
            occurrences.append(row)
            try:
                row["transform_mm"] = matrix_mm(occurrence.transform2)
                child = occurrence.component
                row["component"] = component_id(child)
                walk(child, oid, ancestry)
            except Exception as exc:
                row["refusal"] = f"Occurrence {occurrence.name}: {exc}"
                ctx.warn(row["refusal"])

    walk(root, None, set())
    # Native joint definitions occur once per component, rather than per placement.
    seen = set()
    for component in native_components:
        cid = token(component)
        if cid in seen:
            continue
        seen.add(cid)
        for collection in ("joints", "asBuiltJoints"):
            for joint in items(getattr(component, collection, None)):
                motion = getattr(joint, "jointMotion", None)
                joints.append({"_owner": cid, "name": str(joint.name),
                               "kind": type_name(joint), "motion": type_name(motion),
                               "suppressed": bool(getattr(joint, "isSuppressed", False)),
                               "refusal": f"{type_name(joint)} {joint.name}: {type_name(motion)} origin frames, limits and offsets are not translated"})
    for joint in joints:
        joint.pop("_owner")
    return {"components": components, "occurrences": occurrences, "joints": joints}
