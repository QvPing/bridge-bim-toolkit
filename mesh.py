"""Y-up prism meshes in millimetres."""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

CONCRETE_RGB = (0.76, 0.73, 0.67)


@dataclass
class MeshComponent:
    name: str
    vertices: list[tuple[float, float, float]] = field(default_factory=list)
    faces: list[tuple[int, int, int]] = field(default_factory=list)

    def add(
        self,
        vertices: Iterable[tuple[float, float, float]],
        faces: Iterable[tuple[int, int, int]],
    ) -> None:
        offset = len(self.vertices)
        self.vertices.extend(vertices)
        self.faces.extend(tuple(i + offset for i in face) for face in faces)


def _area2(poly: list[tuple[float, float]]) -> float:
    return sum(
        poly[i][0] * poly[(i + 1) % len(poly)][1]
        - poly[(i + 1) % len(poly)][0] * poly[i][1]
        for i in range(len(poly))
    )


def _cross2(
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]
) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _point_in_triangle(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
) -> bool:
    eps = 1e-8
    return (
        _cross2(a, b, p) >= -eps
        and _cross2(b, c, p) >= -eps
        and _cross2(c, a, p) >= -eps
    )


def triangulate_polygon(
    points: list[tuple[float, float]],
) -> list[tuple[int, int, int]]:
    """Ear-clip a simple 2D polygon and return counter-clockwise triangles."""
    if len(points) < 3:
        raise ValueError("A polygon requires at least three points")
    poly = list(points)
    if abs(_area2(poly)) < 1e-8:
        raise ValueError("Zero-area section")
    remaining = list(range(len(poly)))
    if _area2(poly) < 0:
        remaining.reverse()
    triangles: list[tuple[int, int, int]] = []
    guard = len(poly) * len(poly)
    while len(remaining) > 3 and guard:
        guard -= 1
        found = False
        for j, current in enumerate(remaining):
            prev_i = remaining[j - 1]
            next_i = remaining[(j + 1) % len(remaining)]
            a, b, c = poly[prev_i], poly[current], poly[next_i]
            if _cross2(a, b, c) <= 1e-8:
                continue
            if any(
                _point_in_triangle(poly[k], a, b, c)
                for k in remaining
                if k not in (prev_i, current, next_i)
            ):
                continue
            triangles.append((prev_i, current, next_i))
            del remaining[j]
            found = True
            break
        if not found:
            raise ValueError(f"Could not triangulate polygon: {points!r}")
    if len(remaining) == 3:
        triangles.append(tuple(remaining))
    return triangles


def add_prism(
    component: MeshComponent,
    polygon_xy: list[tuple[float, float]],
    z0: float,
    z1: float,
) -> None:
    """Add a closed prism from a simple x/y polygon extruded along z."""
    if not math.isfinite(z0) or not math.isfinite(z1) or z1 <= z0:
        raise ValueError("Require z0 < z1")
    poly = list(polygon_xy)
    if any(len(pt) != 2 or not all(map(math.isfinite, pt)) for pt in poly):
        raise ValueError("Expected finite XY points")
    if _area2(poly) < 0:
        poly.reverse()
    cap_tris = triangulate_polygon(poly)
    n = len(poly)
    vertices = [(x, y, z0) for x, y in poly] + [(x, y, z1) for x, y in poly]
    faces: list[tuple[int, int, int]] = []
    faces.extend((c, b, a) for a, b, c in cap_tris)  # outward at z0
    faces.extend((a + n, b + n, c + n) for a, b, c in cap_tris)  # outward at z1
    for i in range(n):
        j = (i + 1) % n
        faces.extend(((i, j, j + n), (i, j + n, i + n)))
    component.add(vertices, faces)


def write_obj(components: list[MeshComponent], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mtl_path = path.with_suffix(".mtl")
    with mtl_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(
            "newmtl concrete\nKd 0.76 0.73 0.67\nKa 0.20 0.19 0.17\nKs 0.05 0.05 0.05\nNs 12\n"
        )
    offset = 1
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(
            "# Bridge BIM Toolkit concrete segment mesh; coordinates in millimetres; Y-up.\n"
        )
        f.write(f"mtllib {mtl_path.name}\n")
        for component in components:
            f.write(f"o {component.name.replace(' ', '_')}\nusemtl concrete\n")
            for x, y, z in component.vertices:
                f.write(f"v {x:.4f} {y:.4f} {z:.4f}\n")
            for a, b, c in component.faces:
                f.write(f"f {a + offset} {b + offset} {c + offset}\n")
            offset += len(component.vertices)


def write_glb(components: list[MeshComponent], path: Path) -> None:
    """Write a self-contained glTF 2.0 binary with vertices in metres."""
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = bytearray()
    buffer_views: list[dict] = []
    accessors: list[dict] = []
    meshes: list[dict] = []
    nodes: list[dict] = []

    def align4() -> None:
        while len(binary) % 4:
            binary.append(0)

    for component in components:
        align4()
        pos_offset = len(binary)
        positions_m = [
            (x / 1000.0, y / 1000.0, z / 1000.0) for x, y, z in component.vertices
        ]
        for v in positions_m:
            binary.extend(struct.pack("<3f", *v))
        pos_length = len(binary) - pos_offset
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": pos_offset,
                "byteLength": pos_length,
                "target": 34962,
            }
        )
        pos_accessor = len(accessors)
        mins = [min(v[i] for v in positions_m) for i in range(3)]
        maxs = [max(v[i] for v in positions_m) for i in range(3)]
        accessors.append(
            {
                "bufferView": len(buffer_views) - 1,
                "componentType": 5126,
                "count": len(positions_m),
                "type": "VEC3",
                "min": mins,
                "max": maxs,
            }
        )

        align4()
        index_offset = len(binary)
        for triangle in component.faces:
            binary.extend(struct.pack("<3I", *triangle))
        index_length = len(binary) - index_offset
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": index_offset,
                "byteLength": index_length,
                "target": 34963,
            }
        )
        index_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": len(buffer_views) - 1,
                "componentType": 5125,
                "count": len(component.faces) * 3,
                "type": "SCALAR",
                "min": [0],
                "max": [max(max(face) for face in component.faces)],
            }
        )

        meshes.append(
            {
                "name": component.name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_accessor},
                        "indices": index_accessor,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        )
        nodes.append({"name": component.name, "mesh": len(meshes) - 1})

    gltf = {
        "asset": {
            "version": "2.0",
            "generator": "Bridge BIM Toolkit dimension-driven model",
            "extras": {"units": "metres", "sourceUnits": "millimetres", "upAxis": "Y"},
        },
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": [
            {
                "name": "Precast concrete",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [*CONCRETE_RGB, 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.88,
                },
                "doubleSided": True,
            }
        ],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    binary += b"\0" * ((4 - len(binary) % 4) % 4)
    total_length = 12 + 8 + len(json_bytes) + 8 + len(binary)
    with path.open("wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total_length))
        f.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        f.write(json_bytes)
        f.write(struct.pack("<II", len(binary), 0x004E4942))
        f.write(binary)
