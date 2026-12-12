# Print Proof

**See the plastic your slicer plans to put down.** Print Proof is a Codex skill and a standalone Python tool for comparing FDM prints. It turns sliced paths into a local layer inspector and Blender Cycles renders.

![A cream tile with a coral sun, gold rays and fine teal waves, reconstructed from extrusion paths](examples/print.png)

## How fine is too fine?

These two close-ups share the same paths, camera, lighting, and 0.16 mm layer height. Only the width of the waves, clouds and rays changes. Look at how much cream shows through between the waves.

| 0.64 mm | 0.36 mm |
| --- | --- |
| ![Thicker raised lines](examples/bold.png) | ![Finer raised lines](examples/fine.png) |

The included example is a synthetic toolpath study. For a real design, compare two exports from your slicer. This will show whether a thin feature disappeared, broke into short runs, or became several neighboring passes.

## Use in Codex

Clone the repo, install NumPy for Python 3.10 or later, and put Blender on your path for rendering. The inspector runs without Blender. Tested with Blender 5.0.1.

```sh
git clone https://github.com/rustyameadows/3d-printer-print-proof-skill.git
cd 3d-printer-print-proof-skill
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install numpy
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -s "$PWD/print-proof" "${CODEX_HOME:-$HOME/.codex}/skills/print-proof"
```

Alternatively, copy the [print-proof](print-proof/) folder into your skills directory. Start a new session with the Python environment available, then try a request like this with your exported files.

> Use $print-proof to compare these two slices. Did the thin lettering survive? Show me the first layer of the accent color, then render the same close-up in both versions.

## Try it from the terminal

Run from the repository root. The demo creates **visualization-only** files. Never send them to a printer.

```sh
python3 examples/demo.py bold.gcode
python3 examples/demo.py fine.gcode --fine
python3 print-proof/scripts/proof.py bold.gcode fine.gcode \
  --label "Bold" --label "Fine" --title "Sun & swell" \
  --detail 2 -2 19 --finishes matte,pla,pla,silk -o proofs/waves
```

Open `proofs/waves/index.html` locally. Drag the slider back to layer 6 and step forward. The waves appear on layers 7 and 8. Toggle **Single layer** to isolate one pass. Hover over a line to read the tool slot, width, and height. Drag to pan and double-click to zoom. Both views move together.

For your own plate, export plain text G-code with comments enabled or a sliced 3MF that includes `Metadata/plate_1.gcode`. Choose a new output folder each time.

```sh
python3 print-proof/scripts/proof.py job.gcode.3mf --inspect-only -o proofs/check
python3 print-proof/scripts/proof.py job.gcode.3mf --views detail \
  --detail 4 6 20 --look sunset --blend -o proofs/close
```

- **Views** include a full print, top-down plan and close-up. Use `--detail X Y WIDTH` in millimeters from the bounding center of the print, with positive Y up. The inspector shows these coordinates. For comparisons, all inputs share the same camera scale. The slider follows physical height across different layer schedules.
- **Light and materials** include a cool studio setup and warm sunset light. Pick `pla`, `matte` or `silk` for each slot. Use `--colors F5E5C6,006867` for an illustrative palette. The original colors stay in the summary.
- **Results** include a self-contained HTML file, numbered PNGs in input order and `summary.json` with available profile settings, warnings and path lengths per layer and slot. Add `--blend` for editable scenes. Use `--help` for plate selection, resolution and sampling.

## What the proof measures

The reader follows positive XY extrusion moves, tessellates arcs, and skips tagged machine routines, towers and supports. It uses slicer width and height comments where available, otherwise it estimates widths from filament feed and heights from Z changes. Each bead has a flattened section, a shallow crown, and rounded ends. The inspector draws the same path data from above.

The most useful evidence is **where the paths go**. A global preset may have object overrides. Check the area of interest on the relevant layer. The width readout measures one path. It cannot predict real flow, opacity, shrinkage, stringing or exact color.

Designed for planar millimeter FDM with linear E. Tested on Bambu Studio exports and small synthetic fixtures with PrusaSlicer and OrcaSlicer comments. Untagged purges can appear. Binary G-code, nonplanar prints, and unsliced models are outside the supported workflow. A plate is limited to 256 MiB of G-code. For large prints, use `--inspect-only`, a detail-only view, or `--render-from-z` to keep the mesh below 600,000 segments. Detail-only scenes keep a margin around the crop.

Processing stays local. The tool reads motion data without executing print commands. The HTML embeds the path geometry, profile labels and any rendered images. Treat it as a copy of your design when sharing.

Run the tests with `python3 -m unittest discover -s tests -v`.
