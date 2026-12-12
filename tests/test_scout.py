"""Camera scouting from small in-memory slices."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "print-proof" / "scripts"))
import proof
from scout import project, recessed, samples, scout, unobstructed
from toolpaths import load


class Cameras(unittest.TestCase):
    def test_foreground_wins_even_when_printed_first(self):
        # Two features coincide in the camera projection, 45 degrees from the front.
        xyz = np.array([[0, -2, 3], [0, 0, 1], [3, 0, 1.]])
        ids, _ = project(xyz, .5, 0, 45)
        self.assertEqual(set(ids[ids >= 0]), {0, 2})
        # A wall between coarse samples also blocks the refinement ray.
        wall = np.array([[3.1, 0, -5, -2., 5, -2., .42, .2]])
        self.assertFalse(unobstructed(wall, xyz[1], [0, 45]))
        self.assertTrue(unobstructed(wall, xyz[1], [180, 45]))

    def test_recessed_floor_seen_through_a_neck_is_penalized(self):
        depth = np.full((9, 9), 33.)
        depth[3:6, 3:6] = 2.
        self.assertTrue(recessed(depth, 2, 16))
        self.assertFalse(recessed(depth, 33, 16))
        depth[depth == 33.] = -np.inf  # open background
        self.assertFalse(recessed(depth, 2, 16))

    def test_focus_stays_on_hollow_wall_and_view_is_repeatable(self):
        t = np.linspace(0., np.pi*2, 65)
        xy = np.column_stack((6*np.cos(t), 6*np.sin(t)))
        s = np.array([[.2*z, 0, *a, *b, .42, .2] for z in range(1, 61)
                      for a, b in zip(xy[:-1], xy[1:])])
        frames = scout(s, [12.42, 12.42, 12])
        self.assertEqual(frames, scout(s, [12.42, 12.42, 12]))
        for frame in frames.values():
            x, y, span = frame["detail"]
            self.assertAlmostEqual(np.hypot(x, y), 6, delta=.02)
            self.assertAlmostEqual(frame["focus"], frame["top"] - .1)
        self.assertNotEqual(frames["detail"]["detail_angle"], frames["alternate"]["detail_angle"])
        self.assertLess(frames["inspect"]["detail"][2], frames["detail"]["detail"][2])

    def test_only_connected_extrusions_on_one_layer_make_a_turn(self):
        rows = np.array([[.2, 0, -6, 0, 0, 0, .42, .2],
                         [.2, 0, 0, 0, 0, 5, .42, .2]])
        inspect = scout(rows, [6.42, 5.42, .2])["inspect"]
        self.assertEqual(inspect["cue"], "tight turn")
        self.assertEqual(inspect["segment"], 1)
        for column, value in [(0, .4), (1, 1), (2, .1)]:
            changed = rows.copy()
            changed[1, column] = value
            self.assertFalse(samples(changed, .5)[-1].any())

    def test_narrow_exposed_pass_beats_normal_width(self):
        rows = np.array([[.2, 0, -8, y, 8, y, .31 if y == 0 else .42, .2]
                         for y in range(-4, 5)])
        frame = scout(rows, [16.42, 8.42, .2])["inspect"]
        self.assertEqual(frame["cue"], "narrow pass")
        self.assertEqual(frame["width"], .31)

    def test_arc_segments_share_a_line_and_section_reports_original_location(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "arc.gcode"
            path.write_text(";LAYER_CHANGE\n;WIDTH:0.4\nM83\nG0 X1 Y0 Z.2\n"
                            "G1 X2 E.2\nG0 Z.4\nG3 I-2 J0 E1\n")
            lines = []
            s, _ = load(path, line_numbers=lines)
            self.assertGreater(len(s), 4)
            self.assertEqual(lines, [5]+[7]*(len(s)-1))
            args = proof.parse_args([str(path), "-o", str(path.parent / "test"),
                                     "--render-from-z", ".3", "--views", "detail,alternate,inspect"])
            out = io.StringIO()
            with patch.object(proof, "render") as render, patch.object(proof.shutil, "which",
                        return_value="blender"), redirect_stdout(out):
                proof.run(args)
            self.assertEqual(out.getvalue().count("G-code line 7 "), 3)
            self.assertEqual(set(render.call_args.args[1]["macros"]), {"detail", "alternate", "inspect"})

    def test_manual_focus_wins_over_a_taller_rim(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "wall.gcode"
            path.write_text(";LAYER_CHANGE\n;WIDTH:0.42\nM83\nG0 X0 Y0 Z.2\n"
                            "G1 X5 E.2\nG0 Z.4\nG1 X0 E.2\n")
            args = proof.parse_args([str(path), "-o", str(path.parent / "test"),
                                     "--views", "detail", "--detail", "0", "0", "3",
                                     "--focus-z", ".13", "--detail-angle", "0", "21"])
            with patch.object(proof, "scout") as auto, patch.object(proof, "render") as render, \
                    patch.object(proof.shutil, "which", return_value="blender"):
                proof.run(args)
            auto.assert_not_called()
            self.assertEqual(render.call_args.args[1]["macros"]["detail"], dict(
                detail=[0., 0., 3.], focus=.13, detail_angle=[0, 21]))


if __name__ == "__main__":
    unittest.main()
