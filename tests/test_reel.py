"""Production shots should follow the slice without inventing connecting moves."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "print-proof" / "scripts"))
import proof
import reel


class Deposition(unittest.TestCase):
    def test_tip_traverses_length_and_skips_travel(self):
        rows = np.array([[.2, 0, 0, 0, 3, 4, .4, .2],
                         [.4, 1, 6, 7, 6, 27, .4, .2]])
        dist = np.array([0, 5, 25])
        for pos, index, point in [(2.5, 0, (1.5, 2)), (5, 0, (3, 4)), (6, 1, (6, 8))]:
            i, xy = reel.tip_at(rows, dist, pos)
            self.assertEqual(i, index)
            np.testing.assert_allclose(xy, point)

    def test_track_late_color_across_fine_segments_but_stop_at_travel(self):
        rows = np.array([[.2, 0, 0, i, 100, i, .4, .2] for i in range(40)] +
                        [[.4, 1, i, 1, i+1, 1, .4, .2] for i in range(12)] +
                        [[.4, 1, 90, 1, 95, 1, .4, .2]])
        source = rows.copy()
        shots = list(reel.timeline(rows, 288))
        self.assertEqual(len(shots), 288)
        self.assertEqual(list(dict.fromkeys(f[0] for f in shots)),
                         ["first", "build", "accent", "finish", "detail", "hero"])
        indices = [i for _, _, i, _, _ in shots]
        self.assertEqual(indices, sorted(indices))
        feature = [(i, xy) for name, _, i, xy, track in shots if name == "accent"]
        self.assertTrue(all(40 <= i < 52 for i, _ in feature))
        np.testing.assert_allclose(np.diff([xy[0] for _, xy in feature]), 10.4/len(feature))
        np.testing.assert_array_equal(shots[-1][3], rows[-1, 4:6])
        np.testing.assert_array_equal(rows, source)

    def test_one_stroke_and_minimum_duration(self):
        rows = np.array([[.2, 0, 0, 0, 5, 0, .42, .2]])
        shots = list(reel.timeline(rows, 12))
        x = [s[3][0] for s in shots]
        self.assertGreater(x[0], 0)
        self.assertEqual(x, sorted(x))
        self.assertEqual(x[-1], 5)
        self.assertEqual(len({s[0] for s in shots}), 6)


class Options(unittest.TestCase):
    def test_reel_is_opt_in(self):
        args = ["print.gcode", "-o", "render"]
        still = proof.parse_args(args)
        self.assertFalse(still.reel)
        self.assertEqual((still.pixels, still.samples, still.views), (1500, 56, ["hero", "detail"]))
        film = proof.parse_args(args + ["--reel", "--no-tip"])
        self.assertEqual((film.seconds, film.fps, film.pixels, film.no_tip), (12, 24, 1280, True))
        for flags in (["--seconds", "2"], ["--reel", "--views", "plan"], ["--reel", "--blend"],
                      ["--reel", "--render-from-z", "1"], ["--reel", "--pixels", "321"],
                      ["--reel", "--seconds", "nan"], ["--reel", "--fps", "0"],
                      ["--reel", "--seconds", ".1"], ["second.gcode", "--reel"]):
            with self.subTest(flags=flags), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                proof.parse_args(args + flags)

    def test_missing_frame_stops_encoding(self):
        with TemporaryDirectory() as tmp:
            args = proof.parse_args(["x.gcode", "--reel", "-o", tmp])
            (Path(tmp) / "000000.png").touch()
            with self.assertRaisesRegex(ValueError, "frame 1"):
                reel.encode(args, Path(tmp), 12)
            self.assertFalse((Path(tmp) / "reel.mp4").exists())
