"""Optional production reel. Distances are millimeters of deposited path, not machine time."""

import math
from pathlib import Path
import shutil
import subprocess

import numpy as np


def add_options(parser):
    film = parser.add_argument_group("production reel")
    film.add_argument("--reel", action="store_true", help="Render one 16:9 MP4 instead of stills")
    film.add_argument("--camera-plan", type=Path, help="Directed per-frame camera and deposition JSON")
    film.add_argument("--optics", action="store_true", help="Render a camera plan with the Embree 4 CPU studio")
    film.add_argument("--seconds", type=float, help="Reel length (default 12)")
    film.add_argument("--fps", type=int, help="Frame rate (default 24)")
    film.add_argument("--no-tip", action="store_true", help="Omit the illustrative nozzle")
    film.add_argument("--audio", type=Path, help="Local soundtrack, trimmed or padded to length")
    film.add_argument("--ffmpeg", help="FFmpeg executable with libx264")


def validate(args, parser):
    if not args.reel:
        if args.optics or args.camera_plan or args.no_tip or any(v is not None for v in (args.seconds, args.fps, args.audio, args.ffmpeg)):
            parser.error("Video options require --reel.")
        return
    if len(args.inputs) != 1 or args.blend or args.render_from_z is not None or args.views:
        parser.error("Use --reel with one complete print, without --views, --blend or --render-from-z.")
    if args.optics and (not args.camera_plan or args.look != "studio"):
        parser.error("Use --optics with --camera-plan and the studio look.")
    if args.camera_plan and (args.detail or args.detail_angle):
        parser.error("Choose either a directed camera plan or an automatic detail.")
    args.seconds = 12 if args.seconds is None else args.seconds
    args.fps = 24 if args.fps is None else args.fps
    if args.pixels % 2 or not 1 <= args.fps <= 120:
        parser.error("Choose an even reel width and 1–120 fps.")
    if not math.isfinite(args.seconds) or not 12 <= args.seconds * args.fps <= 999999:
        parser.error("Choose a duration and frame rate giving 12 to 999999 frames.")
    if args.audio is not None and not args.audio.is_file():
        parser.error("Choose an existing local audio file.")


def encoder(args):
    exe = shutil.which(args.ffmpeg or "ffmpeg")
    if not exe and not args.ffmpeg:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
            exe = get_ffmpeg_exe()
        except (ImportError, RuntimeError):
            pass
    if not exe:
        raise ValueError("For --reel, install FFmpeg with libx264 or imageio-ffmpeg, or set --ffmpeg.")
    codecs = subprocess.check_output([exe, "-v", "error", "-encoders"], text=True).split()
    if "libx264" not in codecs or (args.audio and "aac" not in codecs):
        raise ValueError("Choose FFmpeg with libx264 and, for sound, AAC.")
    if args.audio:
        subprocess.run([exe, "-v", "error", "-nostdin", "-i", str(args.audio.resolve()),
                        "-map", "0:a:0", "-t", "0.1", "-f", "null", "-"], check=True)
    return exe


def encode(args, tmp, count, raw_width=None):
    ext = "rgb" if raw_width else "png"
    for i in range(count):
        if not (tmp / f"{i:06}.{ext}").is_file():
            raise ValueError(f"Blender did not produce frame {i}.")
    dest = tmp / "reel.mp4"
    ff = [args.ffmpeg, "-v", "error", "-nostdin", "-xerror"]
    cmd = ff + ["-n"]
    if raw_width:
        cmd += ["-f", "rawvideo", "-pixel_format", "rgb24", "-video_size",
                f"{raw_width}x{raw_width*9//16}", "-framerate", str(args.fps), "-i", "pipe:0"]
    else:
        cmd += ["-framerate", str(args.fps), "-start_number", "0", "-i", str(tmp / "%06d.png")]
    if args.audio:
        cmd += ["-i", str(args.audio.resolve()), "-map", "0:v:0", "-map", "1:a:0",
                "-af", "apad", "-shortest", "-c:a", "aac", "-b:a", "192k"]
    if raw_width:
        height = 2*round(args.pixels*9/32)
        cmd += ["-vf", f"scale={args.pixels}:{height}:flags=lanczos:out_color_matrix=bt709,"
                "setsar=1,eq=contrast=1.04:saturation=1.01", "-colorspace", "bt709",
                "-color_primaries", "bt709", "-color_trc", "bt709"]
    cmd += ["-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dest)]
    if raw_width:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            with proc.stdin as stream:
                for i in range(count):
                    with (tmp / f"{i:06}.rgb").open("rb") as src:
                        if src.seek(0, 2) != raw_width*(raw_width*9//16)*3:
                            raise ValueError(f"Incomplete frame {i}.")
                        src.seek(0)
                        shutil.copyfileobj(src, stream)
        if proc.returncode:
            raise ValueError("Video encoding failed.")
    else:
        subprocess.run(cmd, check=True)
    log = subprocess.check_output(ff + ["-progress", "pipe:1", "-i", str(dest),
                                        "-f", "null", "-"], text=True)
    if f"frame={count}" not in log.splitlines():
        raise ValueError("Decoded movie length differs from the planned frame count.")
    with dest.open("rb") as src, (args.out / dest.name).open("xb") as out:
        shutil.copyfileobj(src, out)
    print(args.out / dest.name)


def tip_at(rows, distances, position):
    """Return the active row and its clipped endpoint. Never traverse gaps."""
    i = int(np.searchsorted(distances[1:], position))
    start, end = rows[i, 2:4], rows[i, 4:6]
    fraction = (position - distances[i]) / (distances[i+1] - distances[i])
    return i, start + fraction * (end - start)


def tracking_passes(rows, distances):
    """Pick an early run and a later accent, each on one tool and layer."""
    gap = np.linalg.norm(rows[1:, 2:4] - rows[:-1, 4:6], axis=1) > 1e-5
    change = np.any(rows[1:, :2] != rows[:-1, :2], axis=1)
    cuts = np.r_[0, np.flatnonzero(gap | change) + 1, len(rows)]
    starts = cuts[:-1]
    total = distances[-1]
    for lo, hi in ((0, .14), (.52, 1.)):
        a = np.maximum(distances[starts], total * lo)
        b = np.minimum(distances[cuts[1:]], total * hi)
        span = 26 * rows[starts, 6]
        # Prefer a long enough take, then an early turn or a fresh filament.
        accent = rows[starts, 1] != rows[0, 1]
        curved = np.minimum(np.diff(cuts) - 1, 8) / 8
        merit = np.minimum((b - a) / span, 1) * (1 + .15 * curved + (.6 if lo else 0) * accent)
        j = int(np.argmax(merit))
        # A logo can occupy less than 1% of the whole print. Reserve the
        # tail of its own run for the next shot, never a percentage of the job.
        available = (b[j] - a[j]) * (.85 if b[j] == total else 1.)
        start, end = a[j], min(b[j], a[j] + min(span[j], available))
        # Frame the whole turn with a stable heading instead of swiveling at each vertex.
        i, p = tip_at(rows, distances, start + .12 * (end - start))
        _, q = tip_at(rows, distances, start + .84 * (end - start))
        dx, dy = q - p
        yield start, end, math.degrees(math.atan2(dy, dx)), rows[i, 6]


def timeline(rows, count):
    """Yield shot, local progress, active segment, XY endpoint and tracking camera."""
    dist = np.r_[0., np.cumsum(np.linalg.norm(rows[:, 4:6] - rows[:, 2:4], axis=1))]
    opening, feature = tracking_passes(rows, dist)
    total = dist[-1]
    beats = [("first", .18, opening[0], opening[1], opening),
             ("build", .39, opening[1], feature[0], None),
             ("accent", .58, feature[0], feature[1], feature),
             ("finish", .71, feature[1], total, None),
             ("detail", .83, total, total, None),
             ("hero", 1., total, total, None)]
    prev = 0
    for name, stop, start, end, track in beats:
        cut = round(stop * count)
        for f in range(prev, cut):
            t = (f - prev + 1) / (cut - prev)
            eased = t*t*(3 - 2*t)
            # Ease the camera independently. Evenly spaced mm keep fine curves moving.
            at = end if f == cut-1 else start + t * (end - start)
            i, xy = tip_at(rows, dist, at)
            yield name, eased, i, xy, track
        prev = cut
