---
name: print-proof
description: Make realistic Blender renders of deposited FDM filament from a 3D model, sliced 3MF or G-code. Use for 3D print previews, macro shots of extruded linework and matched renders of different print settings.
---

# Print Proof

Render the physical strands of the print and show the images directly in chat. Default to a full view and one close-up. If the user wants to see a specific detail, give it priority.

## Choose the input

- Use existing G-code or the requested plate of a sliced 3MF directly. To change a nozzle, layer height or slicing process, use the original unsliced model.
- For a configured 3MF, keep its orientation, profiles and colors unless the user requests a change. For STL, OBJ or model-only 3MF, use the intended printer, nozzle and process from the request or project context. Resolve a missing printer choice before slicing if it matters. Do not infer which printer to use from a previous job on another machine.
- The script slices models in a temporary directory with local Bambu Studio. If the source format needs conversion, use a local CAD tool to export a millimeter mesh without changing the source. If the user prefers another slicer, use its exported paths. No printer connection is needed.

## Render

Run from this skill directory with Python 3.10+, NumPy and Blender Cycles. Choose a new output folder. Examples use an illustrative machine and dimensions.

```sh
python3 scripts/proof.py job.gcode.3mf -o renders
python3 scripts/proof.py project.3mf --plate 1 --finishes matte,silk,pla,pla -o print
python3 scripts/proof.py tile.stl --printer P2S --nozzle 0.4 --layer-height 0.16 --walls arachne --colors E8D9C1 -o tile
python3 scripts/proof.py first.gcode second.gcode --views detail --detail 2 5 18 -o pair
```

- Default views are `hero,detail`. The script chooses a macro from the upper paths. Set `--detail X Y WIDTH` in mm from the print center (+Y up) to frame lettering, seams, crossings or narrow gaps. Use `--views plan` for an overhead draft if needed. For comparisons pass both inputs together so framing and scale match.
- To match a print photo, use the corresponding revision and look for distinctive intersections or turns to locate the same area in the slice. Set `--detail-angle AZIMUTH ELEVATION` in degrees. Azimuth starts at the front (−Y) and turns toward the right (+X). Try 25° elevation for sidewalls or 55° for top passes. Keep the source unchanged. Match the finish and palette visually when requested, and describe any estimates.
- `--look studio` uses soft raking light. `--look sunset` gives warm, longer shadows. Prefer the slicer's colors. Use `--colors` for a requested palette or uncolored mesh, and `--finishes` for per-slot PLA, matte or silk. Use `--filament` to change the slicing preset for every slot. Keep finishes and lighting consistent when comparing geometry.
- Use `--pixels 640 --samples 8` for drafts. For large meshes try a targeted `--views detail` or `--render-from-z MM` for an upper section. Keep enough underlying layers to fill the frame. Save an editable scene with `--blend` only if requested.

Check the console for unexpected profiles, colors or estimated widths. Open the PNGs, confirm the intended details are in focus and reframe if needed. Embed the best images inline in the reply with minimal text. Mention material assumptions or a test slice briefly where relevant. The paths represent planned deposition. Surface finish, flow marks and squish are visual approximations.
