"""Model and plate routing tests without external applications."""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "print-proof" / "scripts"))
import slicing


class Slicing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.parser = argparse.ArgumentParser()
        self.parser.add_argument("--plate", type=int, default=1)
        slicing.add_arguments(self.parser)

    def test_existing_paths_bypass_slicer(self):
        args = self.parser.parse_args(["--slicer", "missing"])
        text = self.root / "sample.gcode"
        text.write_text("G0 X10")
        self.assertEqual(slicing.resolve_input(text, args, self.root), (text, 1))
        project = self.root / "sample.3mf"
        with ZipFile(project, "w") as z:
            z.writestr("Metadata/plate_2.gcode", "G0 X10")
        with self.assertRaisesRegex(ValueError, "Missing plate 1"):
            slicing.resolve_input(project, args, self.root)
        args.plate = 2
        self.assertEqual(slicing.resolve_input(project, args, self.root), (project, 2))

    def test_project_keeps_placement_and_printer(self):
        project = self.root / "input.3mf"
        config = json.dumps({"printer_settings_id": "Example 0.4 nozzle"})
        with ZipFile(project, "w") as z:
            z.writestr("Metadata/project_settings.config", config)
        original = project.read_bytes()

        def fake_slice(cmd, **kwargs):
            work = kwargs["cwd"]
            self.assertEqual(work / "home", Path(kwargs["env"]["HOME"]))
            self.assertEqual(cmd[cmd.index("--arrange") + 1], "0")
            self.assertEqual(cmd[cmd.index("--slice") + 1], "2")
            self.assertNotIn("--load-settings", cmd)
            with ZipFile(work / "slice.3mf", "w") as z:
                z.writestr("Metadata/project_settings.config", config)
                z.writestr("Metadata/plate_2.gcode", "G0 X10")
            return slicing.subprocess.CompletedProcess(cmd, 0)

        args = self.parser.parse_args(["--plate", "2", "--slicer", sys.executable])
        with patch.object(slicing.subprocess, "run", fake_slice):
            result, num = slicing.resolve_input(project, args, self.root / "scratch")
        self.assertEqual(num, 2)
        self.assertTrue(result.exists())
        self.assertEqual(project.read_bytes(), original)

    def test_raw_model_presets_and_colors(self):
        printer = "Bambu Lab Example 0.4 nozzle"
        profiles = {"machine": {printer: {"name": printer, "default_filament_profile": ["PLA"]}},
                    "process": {"0.16mm High Quality": {"compatible_printers": [printer]}},
                    "filament": {"PLA": {"inherits": "base"}, "base": {"filament_type": ["PLA"]}}}
        for group, data in profiles.items():
            folder = self.root / group
            folder.mkdir()
            for name, item in data.items():
                (folder / (name + ".json")).write_text(json.dumps(item))
        args = self.parser.parse_args(["--profiles", str(self.root), "--printer", "Example",
                                       "--layer-height", ".16", "--walls", "arachne"])
        colors = ["#123456", "#abcdef"]
        machine, cmd = slicing._settings(args, "exe", {"filament_colour": colors}, self.root)
        self.assertEqual(machine, printer)
        self.assertIn("filament0.json;filament1.json", cmd)
        for i, color in enumerate(colors):
            slot = json.loads((self.root / f"filament{i}.json").read_text())
            self.assertEqual(slot["filament_colour"], [color])
            self.assertEqual(slot["filament_type"], ["PLA"])
        self.assertEqual(json.loads((self.root / "process.json").read_text())["wall_generator"],
                         "arachne")

    def test_bare_model_needs_machine(self):
        args = self.parser.parse_args(["--slicer", sys.executable])
        with self.assertRaisesRegex(ValueError, "--printer"):
            slicing.resolve_input(self.root / "input.stl", args, self.root)


if __name__ == "__main__":
    unittest.main()
