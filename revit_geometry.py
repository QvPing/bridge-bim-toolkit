"""In-memory solids for a Revit Python.NET context. No document writes."""

import math

import clr

clr.AddReference("RevitAPI")
from Autodesk.Revit.DB import (
    XYZ,
    Arc,
    BooleanOperationsType,
    BooleanOperationsUtils,
    CurveLoop,
    ElementId,
    GeometryCreationUtilities,
    Line,
    Plane,
    Solid,
    SolidOptions,
    TessellatedFace,
    TessellatedShapeBuilder,
    TessellatedShapeBuilderFallback,
    TessellatedShapeBuilderTarget,
)
from System.Collections.Generic import List

MM = 1.0 / 304.8


def xyz(p):
    return XYZ(p[0] * MM, p[1] * MM, p[2] * MM)


def polyloop(points):
    loop = CurveLoop()
    for a, b in zip(points, points[1:] + points[:1]):
        loop.Append(Line.CreateBound(xyz(a), xyz(b)))
    return loop


def section_loop(points, y, fillets=None):
    fillets = fillets or {}
    corners = []
    for i, p in enumerate(points):
        if i not in fillets:
            corners.append((p, p, None))
            continue
        a, b = points[i - 1], points[(i + 1) % len(points)]

        def unit(v):
            d = math.hypot(*v)
            return (v[0] / d, v[1] / d)

        u = unit((a[0] - p[0], a[1] - p[1]))
        v = unit((b[0] - p[0], b[1] - p[1]))
        angle = math.acos(max(-1, min(1, u[0] * v[0] + u[1] * v[1])))
        r = fillets[i]
        t = r / math.tan(angle / 2)
        q1 = (p[0] + u[0] * t, p[1] + u[1] * t)
        q2 = (p[0] + v[0] * t, p[1] + v[1] * t)
        bis = unit((u[0] + v[0], u[1] + v[1]))
        c = (
            p[0] + bis[0] * r / math.sin(angle / 2),
            p[1] + bis[1] * r / math.sin(angle / 2),
        )
        mid = (c[0] - bis[0] * r, c[1] - bis[1] * r)
        corners.append((q1, q2, mid))
    loop = CurveLoop()
    for i, (a, b, mid) in enumerate(corners):
        prev = corners[i - 1][1]
        loop.Append(Line.CreateBound(xyz((prev[0], y, prev[1])), xyz((a[0], y, a[1]))))
        if mid is not None:
            loop.Append(
                Arc.Create(
                    xyz((a[0], y, a[1])), xyz((b[0], y, b[1])), xyz((mid[0], y, mid[1]))
                )
            )
    return loop


def extrude(loops, direction, distance, options):
    return GeometryCreationUtilities.CreateExtrusionGeometry(
        List[CurveLoop](loops), direction, distance * MM, options
    )


def intersect(a, b):
    return BooleanOperationsUtils.ExecuteBooleanOperation(
        a, b, BooleanOperationsType.Intersect
    )


def difference(a, b):
    return BooleanOperationsUtils.ExecuteBooleanOperation(
        a, b, BooleanOperationsType.Difference
    )


def union(a, b):
    return BooleanOperationsUtils.ExecuteBooleanOperation(
        a, b, BooleanOperationsType.Union
    )


def keep(s, normal, point):
    # Revit retains the positive side of this plane.
    n = XYZ(*normal).Normalize()
    return BooleanOperationsUtils.CutWithHalfSpace(
        s, Plane.CreateByNormalAndOrigin(n, xyz(point))
    )


def circle(center, axis, radius):
    center = xyz(center)
    axis = axis.Normalize()
    cross = XYZ.BasisZ if abs(axis.Z) < 0.8 else XYZ.BasisX
    x = axis.CrossProduct(cross).Normalize()
    y = axis.CrossProduct(x).Normalize()
    loop = CurveLoop()
    for start, end in [(0, math.pi), (math.pi, 2 * math.pi)]:
        loop.Append(Arc.Create(center, radius * MM, start, end, x, y))
    return loop


def cylinder(part, options):
    a, b = xyz(part["a"]), xyz(part["b"])
    axis = (b - a).Normalize()
    ro = part.get("ro", part.get("r"))
    ri = part.get("ri", 0)
    if ro is None or ro <= 0 or ri < 0 or a.DistanceTo(b) <= 0:
        raise ValueError("Invalid cylinder")
    loops = [circle(part["a"], axis, ro)]
    if ri > 0:
        if ri >= ro:
            raise ValueError("Invalid tube radii")
        loops.append(circle(part["a"], axis, ri))
    return GeometryCreationUtilities.CreateExtrusionGeometry(
        List[CurveLoop](loops), axis, a.DistanceTo(b), options
    )


def plate(part, options):
    points = part.get("polygon", part.get("points", part.get("pts")))
    if points[0] == points[-1]:
        points = points[:-1]
    vec = xyz(part["vector"])
    loops = [polyloop(points)]
    for h in part.get("holes", []):
        loops.append(circle(h["center"], vec, h["r"]))
    return GeometryCreationUtilities.CreateExtrusionGeometry(
        List[CurveLoop](loops), vec.Normalize(), vec.GetLength(), options
    )


def profile(part, options):
    kind = part["section"]
    dims = part["dims"]
    if kind == "CHS":
        dia, t = dims
        if not 0 < t < dia / 2:
            raise ValueError("Invalid tube thickness")
        return cylinder(
            {"a": part["a"], "b": part["b"], "ro": dia / 2, "ri": dia / 2 - t}, options
        )
    a, b = xyz(part["a"]), xyz(part["b"])
    axis = (b - a).Normalize()
    up = XYZ(*part["up"])
    up = (up - axis * up.DotProduct(axis)).Normalize()
    width = up.CrossProduct(axis).Normalize()

    def loop(coords):
        pts = [a + (width * w + up * h) * MM for w, h in coords]
        result = CurveLoop()
        for p, q in zip(pts, pts[1:] + pts[:1]):
            result.Append(Line.CreateBound(p, q))
        return result

    d, w = dims[:2]
    hw = w / 2
    hd = d / 2
    if min(d, w) <= 0:
        raise ValueError("Invalid section")
    outer = [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
    if kind == "I":
        web, tf = dims[2:]
        v = web / 2
        if not 0 < web < w or not 0 < tf < hd:
            raise ValueError("Invalid web or flange")
        outer = [
            (-hw, -hd),
            (hw, -hd),
            (hw, -hd + tf),
            (v, -hd + tf),
            (v, hd - tf),
            (hw, hd - tf),
            (hw, hd),
            (-hw, hd),
            (-hw, hd - tf),
            (-v, hd - tf),
            (-v, -hd + tf),
            (-hw, -hd + tf),
        ]
    elif kind == "ANGLE":
        if not 0 < dims[2] < min(d, w):
            raise ValueError("Invalid thickness")
        t = dims[2]
        outer = [
            (-hw, -hd),
            (hw, -hd),
            (hw, -hd + t),
            (-hw + t, -hd + t),
            (-hw + t, hd),
            (-hw, hd),
        ]
    elif kind not in ("RHS", "RECT"):
        raise ValueError("Unknown profile " + kind)
    loops = [loop(outer)]
    if kind == "RHS":
        if not 0 < dims[2] < min(hw, hd):
            raise ValueError("Invalid tube thickness")
        t = dims[2]
        iw = hw - t
        ih = hd - t
        loops.append(loop([(-iw, -ih), (iw, -ih), (iw, ih), (-iw, ih)]))
    return GeometryCreationUtilities.CreateExtrusionGeometry(
        List[CurveLoop](loops), axis, a.DistanceTo(b), options
    )


def build_part(part, options):
    kind = part.get("type", "cylinder")
    if kind in ("tube", "cylinder"):
        solid = cylinder(part, options)
    elif kind == "plate":
        solid = plate(part, options)
    elif kind == "profile":
        solid = profile(part, options)
    elif kind == "mesh":
        vertices = [xyz(p) for p in part["vertices"]]
        ts = TessellatedShapeBuilder()
        ts.OpenConnectedFaceSet(True)
        for idx in part["faces"]:
            face = TessellatedFace(
                List[XYZ]([vertices[i] for i in idx]), options.MaterialId
            )
            if not face.IsValidObject:
                raise ValueError("Invalid triangulated steel face")
            ts.AddFace(face)
        ts.CloseConnectedFaceSet()
        ts.Target = TessellatedShapeBuilderTarget.Solid
        ts.Fallback = TessellatedShapeBuilderFallback.Abort
        ts.Build()
        objects = list(ts.GetBuildResult().GetGeometricalObjects())
        if len(objects) != 1 or not isinstance(objects[0], Solid):
            raise ValueError("Triangulation did not form one closed Revit solid")
        solid = objects[0]
    else:
        raise ValueError("Unsupported primitive " + kind)
    for clip in part.get("clips", []):
        normal = XYZ(*clip["normal"]).Normalize()
        origin = xyz(clip["point"])
        cut_solid = BooleanOperationsUtils.CutWithHalfSpace(
            solid, Plane.CreateByNormalAndOrigin(normal, origin)
        )
        if cut_solid is None:
            distances = [
                (v - origin).DotProduct(normal)
                for edge in solid.Edges
                for v in edge.Tessellate()
            ]
            if min(distances) < -0.00001:
                raise ValueError(
                    "Unable to clip steel solid; half-space crosses its boundary"
                )
        else:
            solid = cut_solid
    for cut in part.get("cuts", []):
        solid = BooleanOperationsUtils.ExecuteBooleanOperation(
            solid, build_part(cut, options), BooleanOperationsType.Difference
        )
    if solid.Volume <= 1e-10:
        raise ValueError("Steel part has no positive volume")
    return solid


def make_solid(part):
    options = SolidOptions(ElementId.InvalidElementId, ElementId.InvalidElementId)
    return build_part(part, options)


def rebar_curves(bar):
    """Convert validated millimetre centerlines into native curves without committing."""
    result = []
    for curve in bar["curves"]:
        a, b = xyz(curve["start_mm"]), xyz(curve["end_mm"])
        if curve["type"] == "arc":
            result.append(Arc.Create(a, b, xyz(curve["mid_mm"])))
        elif curve["type"] == "line":
            result.append(Line.CreateBound(a, b))
        else:
            raise ValueError("Unsupported curve")
    return result
