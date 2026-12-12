---
name: print-proof
description: Make realistic Blender renders of deposited FDM filament from a 3D model, sliced 3MF or G-code. Use for 3D print previews, macro shots of extruded linework, matched renders of different print settings, and requested production videos, sizzle reels or time-lapses of a print being made.
---

# Print Proof

Render the physical strands of the print and show the images directly in chat. Default to a full view and one close-up. If the user wants to see a specific detail, give it priority.

## Choose the input

- Use existing G-code or the requested plate of a sliced 3MF directly. To change a nozzle, layer height or slicing process, use the original unsliced model.
- For a configured 3MF, keep its orientation, profiles and colors unless the user requests a change. For STL, OBJ or model-only 3MF, use the intended printer, nozzle and process from the request or project context. Resolve a missing printer choice before slicing if it matters. Do not infer which printer to use from a previous job on another machine.
- The script slices models in a temporary directory with local Bambu Studio. If the source format needs conversion, use a local CAD tool to export a millimeter mesh without changing the source. If the user prefers another slicer, use its exported paths. No printer connection is needed.

## Video on request

When the user asks to see the print being made in motion, follow [Production reels](references/video.md). Plan around the changes a viewer needs to witness. Check in a moving draft that each important action reaches a visible result and the viewer has time to take it in before attention shifts. Revise weak transitions and return the MP4 directly in chat. Keep stills as the default for other requests.

## Render stills

Run from this skill directory with Python 3.10+, NumPy and Blender Cycles. Choose a new output folder. Examples use an illustrative machine and dimensions.

```sh
python3 scripts/proof.py job.gcode.3mf -o renders
python3 scripts/proof.py project.3mf --plate 1 --finishes matte,silk,pla,pla -o print
python3 scripts/proof.py tile.stl --printer P2S --nozzle 0.4 --layer-height 0.16 --walls arachne --colors E8D9C1 -o tile
python3 scripts/proof.py first.gcode second.gcode --views detail --detail 2 5 18 -o pair
```

## Choose the photographs

- Start with `hero,detail`. The automatic detail scouts the print from several elevations and sides. It looks for changes in line direction, relief, neighboring filaments and room around the subject. The full view should make the detail easy to place.
- For an open-ended request, try a few inexpensive drafts in a work folder. For example, run `python3 scripts/proof.py job.gcode --views hero,detail,alternate,inspect --look paper --pixels 640 --samples 12 -o trials`. Open them. Pick the frame where a line leads the eye through a turn, a highlight travels across several layers, or a quiet area sets off a precise edge. Drop near-duplicates. Let the shape suggest the angle.
- `alternate` seeks a different region and elevation. `inspect` moves closer and favors tight turns and relatively narrow passes. Use it when a small feature matters. The console gives the anchor's filament slot, layer top, line width and one-based line in the first input's plate G-code. These are leads. Verify the visible detail before describing it. Check adjacent layers or the original model before suggesting something is missing. A dark crease alone does not establish a gap.
- For a keeper, rerun that view at final quality. To refine the shot, use `--views detail` and copy the printed `--detail X Y WIDTH --focus-z Z --detail-angle AZIMUTH ELEVATION`. X and Y are offsets from the print center (+Y up). Width and bed Z are in mm. Omit Z to refocus on the local top surface. Move the subject off center, tighten the crop or lift the camera if another wall gets in the way. Use `--views plan` to locate details from above.
- For comparisons pass the inputs together. The first slice establishes the common macro cameras. Keep the lighting and finish consistent.
- To match a print photo, use the corresponding revision and look for distinctive intersections or turns to locate the same area in the slice. Set `--detail-angle AZIMUTH ELEVATION` in degrees. Azimuth starts at the front (−Y) and turns toward the right (+X). Try 25° elevation for sidewalls or 55° for top passes. Keep the source unchanged. Match the finish and palette visually when requested, and describe any estimates.
- `--look paper` pairs a side window with a cool rim on warm paper. `--look studio` uses soft raking light. `--look sunset` gives warm, longer shadows. Prefer the slicer's colors. Use `--colors` for a requested palette or uncolored mesh, and `--finishes` for per-slot PLA, matte or silk. Use `--filament` to change the slicing preset for every slot.
- For large meshes try a targeted `--views detail` or `--render-from-z MM` for an upper section. Keep enough underlying layers to fill the frame. Save an editable scene with `--blend` only if requested.

Check the console for unexpected profiles, colors or estimated widths. Open the PNGs, confirm the intended details are in focus and reframe if needed. Embed the best images inline in the reply with minimal text. Mention material assumptions or a test slice briefly where relevant. The paths represent planned deposition. Surface finish, flow marks and squish are visual approximations.
