"""Read planar, millimetre FDM extrusion moves without executing G-code."""

from array import array
import io
import math
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

import numpy as np


_MAX_BYTES = 256 * 1024**2
_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)"
_ARG = re.compile(r"([XYZEIJRP])\s*(" + _NUMBER + r")")
_CMD = re.compile(r"(?:N\d+\s*)?([GMT])0*(\d+(?:\.\d+)?)")
_LAYER = re.compile(r"(?:LAYER_CHANGE\b|CHANGE_LAYER\b|LAYER:\s*-?\d+)")
_IGNORE = ("prime tower", "wipe tower", "purge", "custom", "skirt", "brim",
           "support", "raft", "prime blob")


def _read(path, plate):
    """Only read the requested plate. Never unpack a project to disk."""
    path = Path(path)
    with path.open("rb") as stream:
        prefix = stream.read(8)
        stream.seek(0)
        if prefix.startswith(b"PK") or path.suffix.lower() == ".3mf":
            try:
                with ZipFile(stream) as archive:
                    name = f"Metadata/plate_{plate}.gcode"
                    if name not in archive.namelist():
                        ids = [m[1] for n in archive.namelist()
                               if (m := re.fullmatch(r"Metadata/plate_(\d+)\.gcode", n))]
                        if ids:
                            raise ValueError(f"No plate {plate}. Available plates: {', '.join(ids)}")
                        raise ValueError("No sliced G-code in archive. Slice the plate and export "
                                         "a .gcode.3mf or plain text .gcode file.")
                    with archive.open(name) as member:
                        data = member.read(_MAX_BYTES + 1)
            except BadZipFile as exc:
                raise ValueError("Invalid or damaged 3MF archive.") from exc
        else:
            if plate != 1:
                raise ValueError("Plain G-code contains one plate. Use plate 1.")
            data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("G-code exceeds 256 MiB. Export a smaller plate.")
    if b"\x00" in data or data.startswith(b"GCDE"):
        raise ValueError("Binary input. Export plain text G-code with slicer comments enabled.")
    return data.decode("utf-8-sig", errors="replace")


def _arc(a, b, x, y, args, sign):
    """Return XY vertices and path length. I/J are relative to the start."""
    if "R" in args:
        r = args["R"]
        dx, dy = x - a, y - b
        chord = math.hypot(dx, dy)
        if not chord or chord > 2 * abs(r) + 0.001:
            raise ValueError("Invalid radius for G2/G3 arc.")
        offset = sign * math.copysign(math.sqrt(max(0, r*r - chord*chord/4)), r)
        i, j = dx/2 - offset * dy/chord, dy/2 + offset * dx/chord
    else:
        i, j = args.get("I", 0), args.get("J", 0)
    radius = math.hypot(i, j)
    if not radius or args.get("P", 1) != 1:
        raise ValueError("Expected a single G2/G3 arc with I/J offsets or R radius.")
    cx, cy = a + i, b + j
    start = math.atan2(-j, -i)
    sweep = (sign * (math.atan2(y-cy, x-cx) - start)) % math.tau
    if x == a and y == b:
        sweep = math.tau
    # Limit chord error to 0.0025 mm and keep small radii smooth.
    count = max(1, math.ceil(sweep / min(.15, math.sqrt(.02 / radius))))
    if count > 65536:
        raise ValueError("Arc too large. Check coordinate units and I/J offsets.")
    step = sign * sweep / count
    points = [(cx + radius*math.cos(start + k*step), cy + radius*math.sin(start + k*step))
              for k in range(1, count)]
    points.append((x, y))
    return points, radius * sweep


def _metadata(text):
    header = text[:16384].lower().replace(" ", "")
    slicer = next((name for name in ("Bambu Studio", "OrcaSlicer", "PrusaSlicer", "Cura")
                   if name.lower().replace(" ", "") in header), "Unknown")
    field = re.search(r"(?im)^;\s*filament_colou?r\s*[:=]([^\r\n]+)", text)
    colors = re.findall(r"#[a-f0-9]{6}", field[1].lower()) if field else []
    settings = {}
    for match in re.finditer(
        r"(?im)^[ \t]*;[ \t]*(wall_generator|layer_height|nozzle_diameter|print_settings_id|printer_settings_id|printer_model|filament_settings_id)"
        r"[ \t]*=([^\r\n]+)", text
    ):
        key = match[1].lower()
        settings[key] = match[2].strip()[:2048 if key == "filament_settings_id" else 100]
    return {"slicer": slicer, "colors": colors, "warnings": [], "settings": settings}


def load(path, plate=1, default_width=0.42, default_height=0.2, filament_diameter=1.75,
         *, line_numbers=None):
    """Return a float64 array [top Z, tool, x0, y0, x1, y1, width, height] and metadata.

    Coordinates are in original bed space, tools are zero-based. Ignore tagged
    machine routines while still tracking their moves and extrusion resets.
    Optionally append one-based source line numbers for each emitted segment.
    """
    if not all(math.isfinite(n) and n > 0 for n in (default_width, default_height, filament_diameter)):
        raise ValueError("Fallback dimensions and filament diameter must be positive.")
    text = _read(path, plate)
    info = _metadata(text)
    warnings = info["warnings"]
    # Skip startup purges even when they precede the first tagged feature.
    started = not re.search(r"(?im)^[ \t]*;[ \t]*" + _LAYER.pattern, text)
    if started and not re.search(r"(?im)^[ \t]*;[ \t]*(?:TYPE|FEATURE):", text):
        warnings.append("No layer or feature markers. Untagged purge and support paths may be present.")
    x = y = z = e = 0.0
    relative_xy = relative_e = False
    tool = 0
    top = width = height = None
    last_z = 0.0
    inferred_height = default_height
    hidden = False
    blocks = set()
    rows = array("d")
    estimated = fallback = guessed_height = False
    area = math.pi * (filament_diameter / 2)**2

    for line, raw in enumerate(io.StringIO(text), 1):
        code, _, comment = raw.partition(";")
        code = code.strip().upper()
        if not code:
            tag = comment.strip().upper()
            key, _, value = tag.partition(":")
            if _LAYER.match(tag):
                started = True
                top = height = None
            elif key in {"FEATURE", "TYPE"}:
                hidden = value.strip().lower().replace("_", " ").startswith(_IGNORE)
            elif key == "OBJECT_ID":
                hidden = False
            elif tag in {"WIPE_TOWER_START", "FLUSH_START", "WIPE_START", "CP TOOLCHANGE START"}:
                blocks.add(tag[:-5])
            elif tag in {"WIPE_TOWER_END", "FLUSH_END", "WIPE_END", "CP TOOLCHANGE END"}:
                blocks.discard(tag[:-3])
            elif key in {"Z_HEIGHT", "Z", "LAYER_HEIGHT", "HEIGHT", "LINE_WIDTH", "WIDTH"}:
                val = re.match(_NUMBER, value.lstrip())
                if not val:
                    continue
                n = float(val[0])
                if key in {"Z_HEIGHT", "Z"}:
                    top = n
                elif key in {"LAYER_HEIGHT", "HEIGHT"}:
                    height = n if n > 0 else None
                else:
                    width = n if n > 0 else None
            continue

        match = _CMD.match(code)
        if not match:
            continue
        letter, number = match.groups()
        cmd = letter + number
        if letter == "T":
            if number.isdigit() and int(number) < 255:  # 255 and 1000 can mean unload
                tool = int(number)
        elif cmd in {"M82", "M83"}:
            relative_e = cmd == "M83"
        elif cmd in {"G90", "G91"}:
            relative_xy = cmd == "G91"
        elif cmd in {"G20", "G90.1", "G18", "G19"}:
            raise ValueError(f"Unsupported {cmd}. Export millimetre XY paths with relative I/J.")
        elif cmd in {"G0", "G1", "G2", "G3", "G92"}:
            args = {k: float(v) for k, v in _ARG.findall(code, match.end())}
            if cmd == "G92":
                x, y, z, e = (args.get(k, old) for k, old in zip("XYZE", (x, y, z, e)))
                continue
            a, b = x, y
            if relative_xy:
                x += args.get("X", 0)
                y += args.get("Y", 0)
                z += args.get("Z", 0)
            else:
                x, y, z = args.get("X", x), args.get("Y", y), args.get("Z", z)
            delta = args.get("E", 0) if relative_e else args.get("E", e) - e
            e = e + delta if relative_e else args.get("E", e)
            if not started or hidden or blocks or delta <= 0:
                continue
            if cmd in {"G2", "G3"}:
                points, length = _arc(a, b, x, y, args, 1 if cmd == "G3" else -1)
            else:
                points, length = [(x, y)], math.hypot(x-a, y-b)
            if not length:
                continue  # stationary extrusion, e.g. unretract

            plane = round(top if top is not None else z, 6)
            if not plane:
                plane = default_height
                guessed_height = True
            if plane != last_z:
                inferred_height = round(plane - last_z, 6)
                if inferred_height <= 0 or inferred_height > 4 * default_height:
                    inferred_height = default_height
                    guessed_height = True
                last_z = plane
            h = height or inferred_height
            w = width
            if w is None:
                # Invert the area of a rounded-rectangle bead. Assumes linear E.
                w = area * delta / (length * h) + (1 - math.pi/4) * h
                if not (0.1 * default_width <= w <= 5 * default_width):
                    w = default_width
                    fallback = True
                else:
                    estimated = True
            for u, v in points:
                if a != u or b != v:
                    rows.extend((plane, tool, a, b, u, v, w, h))
                    if line_numbers is not None:
                        line_numbers.append(line)
                a, b = u, v

    if not rows:
        raise ValueError("No model extrusions found. Check plate selection and export plain text "
                         "G-code with positive E moves and slicer comments.")
    if estimated:
        warnings.append(f"Some widths estimated from linear E using {filament_diameter:g} mm filament.")
    if fallback:
        warnings.append(f"Implausible flow estimates replaced with {default_width:g} mm width.")
    if guessed_height:
        warnings.append(f"Used fallback layer height of {default_height:g} mm for missing or uneven Z.")
    result = np.frombuffer(rows, dtype=np.float64).reshape(-1, 8)
    if not np.isfinite(result).all():
        raise ValueError("Non-finite toolpath dimensions.")
    return result, info
