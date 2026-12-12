# Production reels

Use this when the user asks for a video of a print being made. Start with their intended model or slice and the same plate, scale, orientation, colors and finishes as the still proof. Use one input per reel. Keep all intermediate frames and drafts in a work folder.

## Plan around the part

Before rendering, name one moment worth slowing down for. On a plaque it might be the first dark line against a pale base. On a bottle it might be a contour closing around the neck. Scout a few stills when the feature or lighting is unclear.

The standard cut follows six beats in print order.

1. Start tight and low. Watch a bead emerge on an early pass.
2. Widen and accelerate the repetitive build. Leave enough time to read how the base forms.
3. Follow a later uninterrupted pass. The camera favors a different filament when available.
4. Pull back from that area as adjacent lines and the remaining layers arrive.
5. Catch light on the finished surface. Use the scouted close-up or aim it at the feature the user cares about.
6. Ease into a clear full view and give it time to register.

For a custom edit, use the actual order of deposition. Use the scouted G-code line to find a turn or color boundary, then check its neighboring moves. Keep tracking shots on a continuous extrusion. Cut across travel, tool changes and time jumps. Time each stroke by deposited distance and keep the nozzle at the growing endpoint. Show the early material even when most of the runtime belongs to the details.

## Render and review

Run from the skill folder. Reels need FFmpeg with libx264. Use an installed binary, pass `--ffmpeg /path/to/ffmpeg`, or install `imageio-ffmpeg` in the Python environment. Stills have no FFmpeg dependency.

```sh
python3 scripts/proof.py job.gcode.3mf --reel --seconds 4 --fps 8 --pixels 480 --samples 6 --look paper -o work/draft
python3 scripts/proof.py job.gcode.3mf --reel --seconds 12 --fps 24 --pixels 1920 --samples 32 --look paper -o work/final
```

- `--reel` alone makes a silent 12-second, 24 fps, 1280 × 720 H.264 MP4. The standard cut uses an illustrative metal nozzle on the two tracking shots. Try `--no-tip` when the tool hides the line. For sound, use `--audio score.wav` with original or cleared audio. The track starts at zero and is trimmed or padded to fit. Time musical accents and fades before muxing.
- Use `--detail X Y WIDTH`, optionally with `--focus-z Z` and `--detail-angle AZIMUTH ELEVATION`, to direct the finished close-up. The two moving passes are selected automatically. For a bespoke shot list, adapt `timeline` in a working copy of `scripts/reel.py` and the matching camera moves in `movie` in `scripts/render.py`. Keep print geometry unchanged.
- Review the draft across cuts. Check the leading tip, turn direction, visibility of color changes, focus, flicker and whether the final silhouette fits. Inspect the saved MP4 at playback speed, including the last frame and any sound. The encoder also checks the decoded frame count.
- Return `reel.mp4` directly in chat. Keep commentary short. Describe it as a render of planned deposition with compressed timing. Disclose any assumed colors, illustrative hardware or simulated sound. Only add stills or other files when requested.
