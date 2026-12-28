import ast
import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mesh import MeshComponent, add_prism, write_glb, write_obj
from rebar import normalize_input, screen

ROOT = Path(__file__).parent


class ToolkitTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "example.json").read_text(encoding="utf8"))

    def test_clearance(self):
        (hit,) = screen(self.data)["candidates"]
        self.assertEqual(hit, {"rod": "rod-a", "bar": "bar-a", "lower_bound_mm": -4})
        _first, second = screen(self.data, clearance_mm=3)["candidates"]
        self.assertEqual(second["bar"], "bar-b")
        self.assertAlmostEqual(second["lower_bound_mm"], 2, delta=0.101)
        self.assertAlmostEqual(
            normalize_input(self.data)[1]["min_inner_diameter_mm"], 110
        )

    def test_parallel(self):
        self.data["rods"] = [
            {"uid": "rod", "a": [-20, 14, 0], "b": [20, 14, 0], "r": 8}
        ]
        self.assertAlmostEqual(screen(self.data)["candidates"][0]["lower_bound_mm"], 0)

    def test_reject_invalid(self):
        with self.assertRaises(ValueError):
            normalize_input({**self.data, "units": "ft"})
        with self.assertRaises(ValueError):
            normalize_input({**self.data, "bars": self.data["bars"] * 2})
        self.data["bars"][1]["curves"][0]["mid_mm"] = [0, 150, 0]
        with self.assertRaises(ValueError):
            normalize_input(self.data)

    def test_mesh(self):
        obj = MeshComponent("demo")
        add_prism(obj, [(0, 0), (0, 100), (100, 100), (100, 0)], 0, 500)
        self.assertEqual((len(obj.vertices), len(obj.faces)), (8, 12))
        with TemporaryDirectory() as tmp:
            glb = Path(tmp) / "demo.glb"
            write_glb([obj], glb)
            raw = glb.read_bytes()
            self.assertEqual(struct.unpack("<4sII", raw[:12]), (b"glTF", 2, len(raw)))
            length = struct.unpack("<I", raw[12:16])[0]
            self.assertEqual(
                json.loads(raw[20 : 20 + length])["accessors"][0]["max"],
                [0.1, 0.1, 0.5],
            )
            write_obj([obj], glb.with_suffix(".obj"))
            self.assertTrue(glb.with_suffix(".mtl").exists())

    def test_graph_structure(self):
        graph = json.loads((ROOT / "TubeVolume.dyn").read_text(encoding="utf8"))
        self.assertEqual(graph["View"]["Dynamo"]["RunType"], "Manual")
        self.assertEqual(graph["Nodes"][0]["Id"], graph["View"]["NodeViews"][0]["Id"])
        code = graph["Nodes"][0]["Code"]
        self.assertTrue(
            code.startswith((ROOT / "revit_geometry.py").read_text(encoding="utf8"))
        )
        ast.parse(code)
