"""Geometry and offline report regressions. No Blender installation required."""

from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "print-proof" / "scripts"))
from beads import sweep
import proof


class Geometry(unittest.TestCase):
    def test_bead_envelope_and_caps(self):
        for compact in (True, False):
            rows = np.array([[.36, 2, 0, 5, 8, 5, .4, .16]])
            v, q, t, tools = sweep(rows, compact)
            np.testing.assert_allclose(v.min(0), [-.2, 4.8, .2])
            np.testing.assert_allclose(v.max(0), [8.2, 5.2, .36])
            self.assertEqual(len(tools), len(q) + len(t))
            self.assertTrue(np.all(tools == 2))
            # Every edge has exactly one opposite edge, including both tips.
            edges = Counter((a, b) for f in [*q, *t] for a, b in zip(f, np.roll(f, -1)))
            self.assertTrue(all(n == edges[b, a] == 1 for (a, b), n in edges.items()))
            u = v[q[0]]
            self.assertGreater(np.cross(u[1]-u[0], u[2]-u[1])[1], 0)

    def test_joins_and_tool_changes(self):
        rows = np.array([[.2, 0, 0, 0, 1, 0, .40, .20],
                         [.2, 0, 1, 0, 2, .1, .48, .20],
                         [.2, 1, 2, .1, 3, .1, .40, .20]])
        v, q, t, tools = sweep(rows)
        self.assertTrue(np.isfinite(v).all())
        self.assertEqual(len(t), 2 * len(sweep(rows[:1])[2]))
        self.assertEqual((tools == 1).sum(), len(sweep(rows[-1:])[3]))


class Report(unittest.TestCase):
    def test_layer_lengths_and_escaping(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.gcode"
            path.write_text("; printer_model = Example\n; wall_generator = arachne\n"
                            "; filament_colour = #babeab;#babeab\n;LAYER_CHANGE\n"
                            "M83\nG0 X15 Y30 Z.2\n;WIDTH:.4\nG1 Y38 E1\n"
                            ";LAYER_CHANGE\nT1\nG0 Z.36\nG1 X21 E.8\n")
            out = Path(tmp) / "result"
            args = proof.parse_args([str(path), "--inspect-only", "-o", str(out),
                                     "--label", "</script><script>broken()</script>"])
            proof.run(args)
            html = (out / "index.html").read_text()
            self.assertNotIn("<script>broken()", html)
            self.assertNotIn(str(path), html)
            part = json.loads((out / "summary.json").read_text())["parts"][0]
            self.assertIn("share", part["warnings"][0])
            self.assertEqual(part["settings"]["printer_model"], "Example")
            self.assertEqual(part["settings"]["wall_generator"], "arachne")
            self.assertEqual(part["center_mm"], [18, 34])
            self.assertEqual(part["layers"], [
                {"top_mm": .2, "path_mm_by_slot": {"1": 8}},
                {"top_mm": .36, "path_mm_by_slot": {"2": 6}},
            ])
            with self.assertRaisesRegex(ValueError, "empty output"):
                proof.run(args)


if __name__ == "__main__":
    unittest.main()
