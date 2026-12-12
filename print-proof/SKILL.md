---
name: print-proof
description: Preview a sliced FDM 3D print from G-code or a sliced 3MF. Use for Blender macro renders of extrusion paths, inspecting layers or color coverage, and comparing fine features between slices at the same scale.
---

# Print Proof

Use the toolpaths from the slice the user cares about. Prefer the actual exported plate when investigating a failed print. Check the printer, nozzle, layers and filament slots against the request. A project name, CAD preview or global preset can disagree with the actual moves.

## Get the paths

Accept text G-code or a sliced archive containing `Metadata/plate_N.gcode`. A model-only 3MF, STL or STEP needs slicing first. If the user wants a test slice and local slicer profiles are available, use the intended printer and nozzle and keep the source unchanged. Label that result as a test slice. Otherwise request a sliced plate or the missing profile. Read G-code as data. The proof workflow never sends a job to a printer.

## Make the proof

Run these commands with paths resolved relative to this skill directory. Use Python 3.10+ with NumPy. Blender 4.3+ with Cycles is needed for stills. Use a fresh output directory per run.

```sh
python3 scripts/proof.py plate.gcode.3mf -o proof --detail 0 8 18
python3 scripts/proof.py first.gcode second.gcode -o comparison \
  --label "First" --label "Revised" --detail 0 8 18 --views detail --blend
```

- The default is a full view. Adding `--detail X Y WIDTH` also frames a close-up in mm relative to the center of each print, with +Y up. Locate the detail in the layer inspector first when needed. Check that the feature is inside the crop on every version.
- Use `--inspect-only` for fast diagnosis or when Blender is unavailable. `--plate 2` selects a different plate. Use `--views hero,plan,detail` for all cameras. For large meshes, narrow the frame with `--views detail` or keep just the upper section with `--render-from-z MM`. The latter affects the render only.
- Keep the same camera, lighting and finishes for design comparisons. Use `--look sunset` for warm side light or `--look studio` for the standard softbox. Use `--finishes matte,silk,pla` for per-slot appearance. Color overrides such as `--colors F5E5C6,006867,E54F27` are illustrative. Use the file colors when checking assignments.
- For different nozzles, layer heights or wall generators, compare separately sliced jobs. A palette or camera change cannot reproduce those differences.

## Verify and deliver

Read `summary.json` for captured settings, warnings and path lengths by slot at each Z. Slots are one-based. Global settings may have object overrides. Compare the affected region at the actual height(s) in `index.html` using **Single layer**, then check **Built up** for occlusion. An active slot somewhere on a layer does not establish coverage at a particular detail. Hover for the nominal width of one path. Multiple paths can form a wider line.

Inspect the rendered PNGs. Deliver the standalone HTML and relevant views, plus the editable scene if requested. Explain the design consequence, any mismatches or assumed dimensions, and which file was checked. Bead shape, finish and lighting are simulated. Printed spread, opacity, strings and machine calibration remain uncertain. The HTML contains path geometry and profile labels, so keep private jobs local unless the user asks to share them.
