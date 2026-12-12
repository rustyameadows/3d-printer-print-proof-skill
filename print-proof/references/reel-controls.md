# Reel controls

Run from the skill directory. Use absolute paths for jobs and a new output folder. All modes take one input and write a checked H.264 MP4. Install FFmpeg with libx264 or `imageio-ffmpeg`, or pass `--ffmpeg /path/to/ffmpeg`. No FFmpeg is needed for stills.

The renderer expects planar FDM, up to 600,000 retained segments, and makes a 16:9 film with 12 to 999,999 frames. It skips tagged supports, rafts, purge structures and travel. Continuous spiral or nonplanar paths can turn into steps because each move is drawn at a single height. Use a planar slice for accurate layer geometry.

## Automatic cut

```sh
python3 scripts/proof.py job.gcode.3mf --reel --seconds 6 --fps 12 --pixels 512 --samples 6 -o work/trial
```

`--reel` defaults to 12 seconds, 24 fps, 1280 × 720 and silent audio. The built-in edit selects moves automatically. Aim its finished detail with the usual `--detail`, `--detail-angle` and `--focus-z`. Use `--no-tip` to omit the illustrated tool. Increase samples for a cleaner Cycles render.

## Directing your own camera and timing

Use `--camera-plan /path/to/frames.json` with `--reel` for independent control of the camera, cuts and how much has printed. This replaces the automatic edit. Generate the data with a local script in a work folder. Keep the installed skill unmodified.

To work with a stable slice, add the skill's `scripts` folder to the Python import path. From an empty working directory, use the same input and options for preparation and rendering. For an unsliced model, keep the resulting slice for subsequent renders.

```python
from pathlib import Path
import numpy as np
import proof, reel

args = proof.parse_args([str(source), "--reel", "-o", "draft"])
plate, number = proof.resolve_input(args.inputs[0], args, Path("slicing"))
args.plate = number
rows, info = proof.prepare(plate, args, Path("scratch"))
d = np.r_[0., np.cumsum(np.linalg.norm(rows[:, 4:6] - rows[:, 2:4], axis=1))]
```

Print `plate.resolve()` and `number` for the render command. Each row is top Z, zero-based slot, X0, Y0, X1, Y1, width, height. XY is centered on the bead envelope. Z is absolute from the bed. All lengths are mm. `d[i]` is deposited path length before segment i. `i, xy = reel.tip_at(rows, d, mm)` locates the growing endpoint. At an exact boundary the endpoint belongs to the completed move. For the start of a disconnected stroke sample slightly inside the new move. Break runs at tool or layer changes and gaps between endpoints.

When move `i` finishes an important action, key `mm` to `d[i + 1]` on the frame where it finishes. Check that the result is visible there. If it needs more screen time, keep `mm` at that value for additional frames while the camera settles or the tool lifts. For a cut between views of the same action, compare the endpoint and projected screen position on both sides. A new camera angle should not silently skip the part of the path that explains the change.

Write a JSON array of one object per frame, in playback order, with length `round(seconds * fps)`. No prescribed shot count or frame schedule. Each object uses the following keys.

| Key | Meaning |
| --- | --- |
| `mm` | Required cumulative deposited path length, positive, nondecreasing through `d[-1]`. Hold it steady to move the camera independently. |
| `target` | Required [X, Y, Z] point at the center of the frame in mm. |
| `span` | Required width of the frame in mm at the target plane. |
| `az`, `el` | Required azimuth in degrees from the front (−Y) toward +X and elevation in degrees above the bed. Keep the bottom of the view on the stage and the camera above the surface. |
| `lens`, `roll` | Focal length in mm on a 36 mm wide sensor (default 85) and roll in degrees (default 0). Camera distance is span × lens / 36. |
| `tip`, `lift` | Boolean for the illustrative tool (default false), optional lift in mm for pauses. Keep tracking on one uninterrupted run. |
| `cut` | Integer shot ID, default 0. Change at actual cuts so motion blur stops at the boundary. |
| `focus`, `dof` | Focus distance offset from target plane in mm (positive is farther away), and blur strength (default 0.016, 0 for deep focus). |
| `light`, `gain`, `sweep` | Optional key light angle in **radians** around +Z from +X, exposure multiplier and optical highlight sweep. Defaults 1.2, 1, −1 (off). Sweep progress 0 to 1 is specific to the optional CPU optics renderer. |

```sh
python3 scripts/proof.py plate.3mf --plate 1 --reel --camera-plan frames.json --seconds 12 --fps 24 --pixels 1920 -o work/film
```

Match the duration, fps and plate to the data. For tests, generate fewer frames with the same relative timing. Inspect at speed before committing to a large render.

## Rendering and sound

Blender Cycles is the default. For fast directed renders on Linux, add `--optics` with a camera plan. This optional worker uses Blender's full swept filament meshes, an Embree 4 CPU ray tracer, a dark studio, a moving metal nozzle when enabled, optical defocus and shutter blur. It needs g++ with C++20 and OpenMP, Embree 4 headers and the Embree 4 runtime. Set CPATH for nonstandard header locations. The worker compiles in temporary storage. The optical studio has its own lighting and supersampling. Omit `--look` here. Widths divisible by 32 are efficient. Use `--samples 6` for native-size drafts and `--samples 24` or more for supersampled output. Allow temporary storage for uncompressed RGB frames.

Pass `--audio /path/to/score.wav` with original or cleared audio. The track starts at zero and is trimmed or padded to fit. Shape the sound and fades before muxing. Both modes check frame count after decoding.
