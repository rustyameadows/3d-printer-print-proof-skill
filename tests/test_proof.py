"""Filament geometry and camera regressions. No Blender installation required."""

from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "print-proof" / "scripts"))
from beads import section, sweep
import proof


class Geometry(unittest.TestCase):
    def test_neighbor_press_is_local_and_preserves_envelope(self):
        for compact in (True, False):
            # A positive X run with the return pass to its left.
            rows = np.array([[.16, 0, 0, 0, 25, 0, .42, .16],
                             [.16, 0, 25, .39, 0, .39, .42, .16]])
            plain = sweep(rows[:1], compact)[0]
            count = section(rows[:1, 6], rows[:1, 7], compact)[0].shape[1]
            plain = plain[:count]
            pressed = sweep(rows, compact)[0][:count]
            np.testing.assert_allclose(pressed[:, :2], plain[:, :2])
            np.testing.assert_allclose(pressed.min(0), plain.min(0))
            np.testing.assert_allclose(pressed.max(0), plain.max(0))
            change = pressed[:, 2] - plain[:, 2]
            self.assertGreater(change.max(), .01)
            self.assertTrue((change[plain[:, 1] <= 0] == 0).all())
            for neighbor in ([.16, 0, 25, .43, 0, .43, .42, .16],
                             [.32, 0, 25, .39, 0, .39, .42, .16],
                             [.16, 0, 12, -5, 12, 5, .42, .16]):
                rows[1] = neighbor
                np.testing.assert_allclose(sweep(rows, compact)[0][:count], plain)

    def test_bead_envelope_and_caps(self):
        for compact in (True, False):
            rows = np.array([[.36, 2, 0, 5, 8, 5, .4, .16]])
            v, q, t, tools, flow, axes = sweep(rows, compact)
            np.testing.assert_allclose(v.min(0), [-.2, 4.8, .2])
            np.testing.assert_allclose(v.max(0), [8.2, 5.2, .36])
            self.assertEqual(len(tools), len(q) + len(t))
            self.assertEqual(flow.shape, v.shape)
            np.testing.assert_allclose(axes, np.broadcast_to([1, 0, 0], axes.shape))
            np.testing.assert_allclose(flow[:, 1], v[:, 1] - 5., atol=3e-7)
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
        v, q, t, tools, flow, axes = sweep(rows)
        self.assertTrue(np.isfinite(v).all())
        np.testing.assert_allclose(np.linalg.norm(axes, axis=1), 1, atol=1e-6)
        self.assertEqual(np.unique(flow[:, 2]).size, 2)
        self.assertEqual(len(t), 2 * len(sweep(rows[:1])[2]))
        self.assertEqual((tools == 1).sum(), len(sweep(rows[-1:])[3]))


    def test_closed_loop_shares_last_section(self):
        theta = np.linspace(0, 2*np.pi, 25)
        x, y = np.cos(theta), np.sin(theta)
        rows = np.array([[.16, 0, *p, .4, .16] for p in zip(x[:-1], y[:-1], x[1:], y[1:])])
        v, q, t, slots, flow, axes = sweep(rows)
        self.assertEqual(len(t), 0)
        self.assertEqual(len(q), len(v))
        self.assertTrue(np.all(np.bincount(q.ravel()) == 4))
        self.assertTrue(np.all(np.isfinite(flow)))

    def test_wider_land_at_same_layer_height(self):
        x, y = section(np.array([.4, .65]), np.array([.16, .16]))
        np.testing.assert_allclose(y[0], y[1])
        np.testing.assert_allclose(x[1, :6] - x[0, :6], .125)


class Output(unittest.TestCase):
    def test_oblique_detail_covers_far_edge_at_any_azimuth(self):
        front = proof.detail_padding(20, 5, (0, 20))
        side = proof.detail_padding(20, 5, (90, 20))
        np.testing.assert_allclose(front, side[::-1])
        self.assertGreater(front[1], 35)
        self.assertGreater(front[1], proof.detail_padding(20, 5, (0, 65))[1])

    def test_pre_sliced_renders_only_images_with_shared_camera(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for i, width in enumerate((.42, .56)):
                path = root / f"plate-{i}.gcode"
                path.write_text(f";LAYER_CHANGE\nM83\n;WIDTH:{width}\n;HEIGHT:0.2\n"
                                "G0 X15 Y30 Z.2\nG1 Y38 E1\nT1\nG1 X21 E.8\n")
                paths.append(str(path))
            out = root / "result"
            args = proof.parse_args([*paths, "-o", str(out), "--blender", sys.executable,
                                     "--colors", "fff144,fff144", "--detail-angle", "-53", "23"])
            configs = []

            def mock_blender(cmd, **kwargs):
                config = json.loads(Path(cmd[-1]).read_text())
                rows = np.load(cmd[-2])
                self.assertEqual(rows.shape, (2, 8))
                self.assertTrue(kwargs["check"])
                configs.append(config)
                for png in config["shots"].values():
                    Path(png).touch()

            with patch.object(proof.subprocess, "run", mock_blender):
                proof.run(args)
            self.assertEqual(len(configs), 2)
            self.assertEqual(configs[0]["macros"], configs[1]["macros"])
            self.assertEqual(configs[0]["bounds"], configs[1]["bounds"])
            self.assertTrue(all(cfg["macros"]["detail"]["detail_angle"] == [-53, 23] for cfg in configs))
            self.assertEqual(sorted(p.name for p in out.iterdir()), [
                "01-detail.png", "01-hero.png", "02-detail.png", "02-hero.png"])
            with self.assertRaisesRegex(ValueError, "empty output"):
                proof.run(args)

    def test_frame_near_perimeter_for_plain_part(self):
        xy = np.array([[-6, -6], [6, -6], [6, 6], [-6, 6], [-6, -6]])
        rows = np.array([[.2, 0, *a, *b, .42, .2] for a, b in zip(xy[:-1], xy[1:])])
        frame = proof.scout(rows, [12.42, 12.42, .2])["detail"]
        x, y, span = frame["detail"]
        # The scout may approach any side. Require a point on an actual wall.
        self.assertAlmostEqual(max(abs(x), abs(y)), 6)
        self.assertGreater(min(abs(x), abs(y)) + span / 2, 6)
        self.assertEqual(frame["top"], .2)

    def test_focus_follows_local_surface(self):
        s = np.array([[.2, 0, 0, 0, 6, 0, .4, .2], [4, 0, 0, 8, 6, 8, .4, .2]])
        z = proof.manual_focus(s, [3, 0, 4])
        self.assertEqual(z, .2)
        with self.assertRaisesRegex(ValueError, "outside"):
            proof.manual_focus(s, [30, 0, 4])


if __name__ == "__main__":
    unittest.main()
