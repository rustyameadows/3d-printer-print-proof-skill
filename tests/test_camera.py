"""Directed films must keep the underlying toolpaths and order intact."""

from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "print-proof" / "scripts"))
import beads
import camera
import proof


def frame(mm, **changes):
    return dict(mm=mm, target=[2, 3, .2], az=-30, el=28, span=14) | changes


class Direction(unittest.TestCase):
    def setUp(self):
        self.rows = np.array([[.2, 0, 0, 0, 3, 4, .4, .2],
                              [.2, 0, 3, 4, 3, 6, .4, .2],
                              [.2, 0, 4, 6, 8, 6, .4, .2],
                              [.2, 1, 8, 6, 9, 6, .4, .2],
                              [.4, 1, 9, 6, 9, 7, .4, .2]])

    def read(self, entries, *, count=None, show=True):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "frames.json"
            path.write_text(json.dumps(entries), encoding="utf-8")
            return camera.read_frames(path, self.rows, count or len(entries), show)

    def test_deposit_hold_and_reframe(self):
        original = self.rows.copy()
        frames = self.read([frame(2.5, tip=True), frame(5, tip=True),
                            frame(5, az=0, lens=110, focus=.25), frame(6), frame(13)])
        self.assertEqual([f["i"] for f in frames], [0, 0, 0, 1, 4])
        self.assertEqual([f["fraction"] for f in frames], [.5, 1, 1, .5, 1])
        np.testing.assert_allclose([f["xy"] for f in frames],
                                   [[1.5, 2], [3, 4], [3, 4], [3, 5], [9, 7]])
        self.assertEqual(frames[2]["lens"], 110)
        self.assertFalse(frames[2]["tip"])
        np.testing.assert_array_equal(original, self.rows)

    def test_visible_tool_must_not_teleport(self):
        self.read([frame(4, tip=True), frame(6, tip=True)])
        for a, b in [(7, 8), (11, 12), (12, 13), (1, 13)]:
            frames = [frame(a, tip=True), frame(b, tip=True)]
            with self.subTest(at=a), self.assertRaisesRegex(ValueError, "travel"):
                self.read(frames)
            self.assertFalse(any(f["tip"] for f in self.read(frames, show=False)))
            self.read([frames[0], frame(b, tip=True, cut=1)])

    def test_bad_plan(self):
        with self.assertRaisesRegex(ValueError, "2 frames"):
            self.read([frame(2)], count=2)
        for invalid in ([{}], [frame(1), frame(.5)], [frame(0)], [frame(14)],
                        [frame(1, az=float("nan"))], [frame(1, target=[2, 3])],
                        [frame(1, lens=0)], [frame(1, tilt=15)], [frame(1, tip=1)],
                        [frame(1, cut=1.5)], [frame(1, focus=-200)], [frame(1, gain=-1)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.read(invalid)

    def test_video_options_are_explicit(self):
        base = ["part.gcode", "-o", "render"]
        plan = ["--camera-plan", "data.json"]
        self.assertTrue(proof.parse_args(base + ["--reel", "--optics"] + plan).optics)
        for flags in (plan, ["--optics"], ["--reel", "--optics"],
                      ["--reel", "--detail", "0", "0", "8"] + plan,
                      ["--reel", "--optics", "--look", "paper"] + plan):
            with self.subTest(flags=flags), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                proof.parse_args(base + flags)


class MeshTiming(unittest.TestCase):
    def test_tip_faces_follow_their_own_move_and_material(self):
        rows = np.array([[.2, 0, 0, 0, 2, 0, .4, .2],
                         [.2, 0, 2, 0, 3, 1, .4, .2],
                         [.2, 1, 3, 1, 3, 5, .4, .2]])
        owners = []
        data = beads.sweep(rows, owners=owners)
        for a, b in zip(data, beads.sweep(rows)):
            np.testing.assert_array_equal(a, b)
        _, quads, caps, slots, _, _ = data
        self.assertEqual(tuple(map(len, owners)), (len(quads), len(caps)))
        self.assertEqual(list(np.unique(owners[0])), [0, 1, 2])
        self.assertEqual(owners[1].reshape(4, -1)[:, 0].tolist(), [0, 2, 1, 2])
        np.testing.assert_array_equal(slots, rows[np.concatenate(owners), 1])

    def test_closed_loop_has_no_extra_caps(self):
        a = np.arange(9) * np.pi / 4
        xy = np.column_stack((np.cos(a), np.sin(a)))
        rows = np.array([[.2, 0, *start, *end, .4, .2] for start, end in zip(xy, xy[1:])])
        owners = []
        _, q, t, _, _, _ = beads.sweep(rows, owners=owners)
        self.assertEqual((len(owners[1]), len(t)), (0, 0))
        self.assertEqual(len(q), len(owners[0]))
        np.testing.assert_array_equal(np.bincount(owners[0]), np.full(8, len(q) // 8))
