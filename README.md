# Print Proof

Print Proof is a Codex skill that renders FDM toolpaths in Blender. Give it a 3D model or an existing slice and get a full view and a close-up of the deposited filament in chat. You can also ask for a [production reel](#make-a-production-reel) showing the print taking shape.

![Blender render of a matte jade flask, a tall coral spiral, a round butter yellow bottle and a fluted cobalt bottle](examples/bottles/bottles.png)

[See the bottle close-ups](#bottle-close-ups) · [Install the skill](#use-in-codex) · [Try the sample](#try-the-sample)

Print Proof runs Bambu Studio locally for STL, OBJ and unsliced 3MF models. On a configured project it keeps the plate placement, profiles and filament assignments by default. Text G-code and 3MF plates that contain toolpaths go straight to Blender.

Every deposited line is a 3D mesh. The slicer's line width and layer height control the flattened cross section. Where parallel passes overlap on a layer, their upper edges flatten together. Free edges stay rounded. The sheen follows each turn of the nozzle. The macro camera scouts the sliced paths from several sides and elevations, then aims at a visible strand.

## Use in Codex

Install Blender with Cycles, Python 3.10+ and NumPy. For model slicing, install Bambu Studio with its local printer profiles. The commands below assume macOS or Linux and a new skill location.

```sh
git clone https://github.com/rustyameadows/3d-printer-print-proof-skill.git
cd 3d-printer-print-proof-skill
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install numpy
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -s "$PWD/print-proof" "${CODEX_HOME:-$HOME/.codex}/skills/print-proof"
```

You can also copy the [print-proof](print-proof/) directory into your Codex skills folder. Start a new session with the Python environment available and attach a model or slice.

> Use $print-proof to show me how this will print on a P2S with a 0.4 mm nozzle and 0.16 mm layers. Get close enough to see where the lettering meets the top surface.

## Render from the terminal

Each command writes PNGs to a new folder. Run from the root of the repository.

```sh
python3 print-proof/scripts/proof.py tile.stl --printer P2S --layer-height 0.16 --walls arachne -o renders/tile
python3 print-proof/scripts/proof.py project.3mf --plate 1 -o renders/project
python3 print-proof/scripts/proof.py plate.gcode.3mf --views detail --detail 2 5 18 -o renders/macro
```

- Adjust composition with `--views hero,detail` (default), `--views plan`, or a single view. `--detail X Y WIDTH` uses millimeters relative to the print center, with positive Y up. Pass multiple inputs together to match camera framing.
- Match a photo with `--detail-angle AZIMUTH ELEVATION`. Azimuth turns from the front (−Y) toward the right (+X). Elevation ranges from 15° to 85° above the bed. For example, `--detail-angle 60 25` shows the sidewalls from the front right.
- Choose `--look studio` for soft side light or `--look sunset` for a warm, low sun. `--finishes matte,silk,pla` and `--colors E6DDCE,DCAB62,006867` control appearance in slot order. `--filament` selects an installed slicing preset for the model's slots.
- Set `--blender` or `--slicer` to the application executable if needed. Use `--profiles` for a custom BBL preset directory. Bare models use the selected printer's default process unless you choose `--layer-height` or `--process`. Use a model to change slicing parameters. An existing slice always uses its original paths.

## Make a production reel

> Use $print-proof to make a short product film of this print taking shape. Pick camera angles that help me understand how it's made.

The [filmmaking guide](print-proof/references/video.md) covers how to plan a sequence around the shape of a part, use lens position and lighting to show scale, and judge transitions in a silent draft. It includes ideas for tall profiles, shallow details, solid volumes and repeated forms.

For a quick preview, try the automatic edit.

```sh
python3 print-proof/scripts/proof.py plate.gcode.3mf --reel --seconds 15 --look paper -o renders/film
```

To direct a different edit, use [a camera plan](print-proof/references/reel-controls.md) with `--reel --camera-plan frames.json`. Set framing, focal length, focus, lighting and the amount printed independently for each frame. The renderer follows the slice in deposition order. Use `--no-tip` to hide the illustrative nozzle or `--audio score.wav` to add a local soundtrack.

Reels use Blender and FFmpeg with libx264. Install FFmpeg or run `python3 -m pip install imageio-ffmpeg` in the Python environment. Cycles is the default. An optional Linux renderer for directed films (`--optics`) uses Blender's filament meshes in a dark studio with shutter blur and depth of field. It requires g++ with C++20 and OpenMP, plus Embree 4 headers and runtime. Both renderers write a single `reel.mp4`. Stills remain the default.

## Scout a close-up

```sh
python3 print-proof/scripts/proof.py plate.gcode.3mf --views detail,alternate,inspect \
  --look paper --pixels 640 --samples 12 -o renders/drafts
```

The default **detail** looks for flowing contours, changes in relief and adjacent filaments. **Alternate** seeks a different patch and elevation. **Inspect** gets closer to a tight turn or a relatively narrow extrusion when available. The camera estimates visibility from the paths, so check the draft for obstructions. These cues help select photographs and cannot establish a print defect.

The console shows each target's slot, layer top, line width and one-based G-code line in the first input's slice. Rerun the chosen view at full quality or use `--views detail` with the printed camera arguments to adjust it. Optional `--focus-z` is an absolute bed height in mm for sidewalls and other details below the top. The paper lighting preset uses a warm backdrop, side light and a cool rim.

## Bottle close-ups

Bambu Studio sliced each bottle separately with the **P2S** profile, a **0.4 mm nozzle**, **0.16 mm layers** and Arachne walls. The renders use those paths with custom Blender lighting and camera angles. The colors and PLA finishes are simulated.

| Cobalt silk PLA | Coral PLA |
| --- | --- |
| [![Horizontal layers curve around the flutes and straighten at the shoulder](examples/bottles/blue-flutes.png)](examples/bottles/blue-flutes.png) | [![Short breaks in the layer lines follow the spiral grooves](examples/bottles/coral-spiral.png)](examples/bottles/coral-spiral.png) |
| **Butter yellow PLA** | **Jade matte PLA** |
| [![Individual layers form the screw thread around the bottle neck](examples/bottles/butter-thread.png)](examples/bottles/butter-thread.png) | [![Fine diagonal passes on the flat shoulder meet the stacked walls of the neck](examples/bottles/jade-flask.png)](examples/bottles/jade-flask.png) |

The jade flask comes from Open CASCADE's `bottle.brep` sample. The other three bottles were modeled for this example.

## Try the sample

![Macro render of warm ivory, teal, coral and gold filament laid in overlapping layers](examples/print.png)

Reproduce the sunset tile with the included script. Its synthetic paths are for visualization only. Never send them to a printer.

```sh
python3 examples/demo.py sample.gcode --fine
python3 print-proof/scripts/proof.py sample.gcode --detail 3.4 -1.7 17 \
  --finishes matte,pla,pla,silk --look sunset --pixels 1240 -o renders/sample
```

## Limits

Tested on Linux with Bambu Studio 2.9 and Blender 5.0.1. The reader expects planar, millimeter FDM and linear E. It skips tagged purge, travel and support moves. It estimates missing widths from filament feed and infers unmarked layer heights from Z changes. Untagged machine routines can appear. Binary G-code is unsupported. Export STEP as a millimeter mesh first.

Slicing happens in temporary storage. The tool never sends commands to a printer. Input G-code is limited to 256 MiB per plate. For renders above 600,000 segments, use a focused `--views detail` or an upper section with `--render-from-z`. The renderer estimates contact from nearby paths and keeps their planned widths. Flow, gloss, color and surface texture vary with the actual filament and machine. It cannot predict defects such as stringing or underextrusion.

Run tests with `python3 -m unittest discover -s tests -v`.
