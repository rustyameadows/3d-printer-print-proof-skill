"""Use existing paths directly or run a local, temporary Bambu Studio slice."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import BadZipFile, ZipFile


def add_arguments(parser):
    group = parser.add_argument_group("Model slicing with Bambu Studio")
    group.add_argument("--slicer", default="bambu-studio", help="Local Bambu Studio executable")
    group.add_argument("--profiles", type=Path, help="Installed BBL presets directory")
    group.add_argument("--printer", help="Model such as P2S or a full machine preset name")
    group.add_argument("--nozzle", type=float, help="Nozzle size in mm (default 0.4 for raw models)")
    process = group.add_mutually_exclusive_group()
    process.add_argument("--process", help="Installed process preset name")
    process.add_argument("--layer-height", type=float, help="Select a compatible preset by height in mm")
    group.add_argument("--filament", help="Installed filament preset name for the model's slots")
    group.add_argument("--walls", choices=("arachne", "classic"), help="Global wall generator")


def _profiles(args, exe):
    base = Path(exe).resolve().parent
    candidates = [args.profiles] if args.profiles else [
        base / "resources/profiles/BBL",
        base.parent / "Resources/profiles/BBL",
        Path.home() / ".config/BambuStudio/system/BBL",
        Path.home() / "Library/Application Support/BambuStudio/system/BBL",
        Path.home() / "AppData/Roaming/BambuStudio/system/BBL",
    ]
    for folder in candidates:
        if (folder / "machine").is_dir():
            return folder
    raise ValueError("Set --profiles to the BBL folder containing machine, process and filament.")


def _preset(folder, name, seen=()):
    """Resolve local, named profiles only. Include machine template files in order."""
    if not name or "/" in name or "\\" in name or name in seen:
        raise ValueError(f"Invalid or circular {folder.name} preset reference: {name}")
    path = folder / (name + ".json")
    if not path.is_file():
        raise ValueError(f"No installed {folder.name} preset named {name!r}.")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    result = {}
    parent = data.pop("inherits", "")
    for child in ([parent] if parent else []) + data.pop("include", []):
        result.update(_preset(folder, child, seen + (name,)))
    result.update(data)
    return result


def _process(folder, machine, args):
    if args.process:
        return args.process
    if args.layer_height is None:
        return machine["default_print_profile"]
    matches = []
    for path in folder.glob(f"{args.layer_height:.2f}mm *.json"):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if machine["name"] in data.get("compatible_printers", []):
            matches.append(path.stem)
    if not matches:
        raise ValueError("No matching layer height for this nozzle. Specify a compatible --process.")
    return min(matches, key=lambda s: ("High Quality" not in s, s))


def _project(path, plate):
    """Return None for a sliced job, otherwise the available model settings."""
    if path.suffix.lower() != ".3mf":
        if path.suffix.lower() in {".stl", ".obj"}:
            return {}
        if path.suffix.lower() in {".stp", ".step"}:
            raise ValueError("Export the STEP model as a millimeter STL or 3MF before slicing.")
        return None
    try:
        with ZipFile(path) as z:
            ids = {int(m[1]) for name in z.namelist()
                   if (m := re.fullmatch(r"Metadata/plate_(\d+)\.gcode", name))}
            if plate in ids:
                return None
            if ids and "3D/3dmodel.model" not in z.namelist():
                raise ValueError(f"Missing plate {plate}. Available plates: {sorted(ids)}")
            name = "Metadata/project_settings.config"
            if name not in z.namelist():
                return {}
            if z.getinfo(name).file_size > 16 * 1024**2:
                raise ValueError("3MF project configuration exceeds 16 MiB.")
            data = json.loads(z.read(name))
            if not isinstance(data, dict):
                raise ValueError("Invalid 3MF project settings.")
            return data
    except BadZipFile as exc:
        raise ValueError("Invalid 3MF archive.") from exc


def _machine(args, project):
    name = args.printer or project.get("printer_model")
    if not name:
        if project.get("printer_settings_id") and args.nozzle is None:
            return project["printer_settings_id"]
        raise ValueError("For a bare model, specify --printer or supply a configured 3MF.")
    if not name.lower().startswith("bambu lab "):
        name = "Bambu Lab " + name
    if name.endswith(" nozzle"):
        if args.nozzle and not name.endswith(f" {args.nozzle:g} nozzle"):
            raise ValueError("The selected machine preset conflicts with --nozzle.")
        return name
    nozzle = args.nozzle or float(project.get("nozzle_diameter", [0.4])[0])
    return f"{name} {nozzle:g} nozzle"


def _settings(args, exe, project, scratch):
    installed = project.get("printer_settings_id")
    name = _machine(args, project) if args.printer or args.nozzle or not installed else installed
    switching = name != installed
    if not switching and not any((args.process, args.layer_height, args.filament, args.walls)):
        return name, []
    root = _profiles(args, exe)
    machine = _preset(root / "machine", name)
    machine["printer_settings_id"] = name
    if args.nozzle and float(machine["nozzle_diameter"][0]) != args.nozzle:
        raise ValueError("The selected machine preset conflicts with --nozzle.")
    settings = []
    if switching:
        (scratch / "machine.json").write_text(json.dumps(machine), encoding="utf-8")
        settings.append("machine.json")
    if switching or args.process or args.layer_height or args.walls:
        if not switching and not args.process and not args.layer_height:
            # A minimal process overlay preserves the project's other settings.
            profile = project.get("print_settings_id", machine["default_print_profile"])
            process = {"type": "process", "name": profile, "from": "system",
                       "instantiation": "true", "print_settings_id": profile,
                       "compatible_printers": [name]}
        else:
            profile = _process(root / "process", machine, args)
            process = _preset(root / "process", profile)
            if name not in process.get("compatible_printers", [name]):
                raise ValueError(f"Process {profile!r} is incompatible with {name}.")
            process["print_settings_id"] = profile
        if args.walls:
            process["wall_generator"] = args.walls
        (scratch / "process.json").write_text(json.dumps(process), encoding="utf-8")
        settings.append("process.json")
    cmd = ["--load-settings", ";".join(settings)] if settings else []
    if switching or args.filament:
        profile = args.filament or machine["default_filament_profile"][0]
        filament = _preset(root / "filament", profile)
        if name not in filament.get("compatible_printers", [name]):
            raise ValueError(f"Filament {profile!r} is incompatible with {name}.")
        filament["filament_settings_id"] = [profile]
        colors = project.get("filament_colour") or [None]
        if len(colors) > 255:
            raise ValueError("Too many filament slots.")
        files = []
        for i, color in enumerate(colors):
            entry = filament.copy()
            if color:
                entry["filament_colour"] = [color]
            files.append(f"filament{i}.json")
            (scratch / files[-1]).write_text(json.dumps(entry), encoding="utf-8")
        cmd += ["--load-filaments", ";".join(files)]
    return name, cmd


def resolve_input(path, args, scratch):
    """Return (path to text G-code or sliced 3MF, plate number). Use one scratch dir per input."""
    path = Path(path)
    project = _project(path, args.plate)
    if project is None:
        return path, args.plate
    for n in (args.nozzle, args.layer_height):
        if n is not None and not 0 < n < 20:
            raise ValueError("Check nozzle and layer dimensions in millimeters.")
    exe = shutil.which(args.slicer)
    if not exe:
        raise ValueError("Bambu Studio is needed to slice this model. Set --slicer to its executable.")
    scratch = Path(scratch).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    machine, settings = _settings(args, exe, project, scratch)
    home = scratch / "home"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
               XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"),
               TMPDIR=str(home), DISPLAY="", WAYLAND_DISPLAY="")
    output = scratch / "slice.3mf"
    arranged = project.get("printer_settings_id")
    cmd = [str(Path(exe).absolute()), "--datadir", str(home / "data"), "--debug", "2",
           "--arrange", "0" if arranged else "1", "--orient", "0", *settings,
           "--slice", str(args.plate) if arranged else "0", "--export-3mf", output.name,
           str(path.resolve())]
    print(f"Test slice · {machine} · plate {args.plate}", file=sys.stderr, flush=True)
    try:
        run = subprocess.run(cmd, cwd=scratch, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=600)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Local slicing exceeded ten minutes.") from exc
    if run.returncode or not output.is_file():
        message = run.stdout.decode(errors="replace")[-700:]
        status = scratch / "result.json"
        if status.exists():
            message = json.loads(status.read_text(encoding="utf-8")).get("error_string") or message
        raise ValueError(f"Local slice failed. {message}")
    with ZipFile(output) as z:
        if f"Metadata/plate_{args.plate}.gcode" not in z.namelist():
            raise ValueError(f"No paths on plate {args.plate}. Check model placement.")
        selected = json.loads(z.read("Metadata/project_settings.config"))
        if selected.get("printer_settings_id") != machine:
            raise ValueError(f"Slicer selected a different machine than {machine}.")
        if args.layer_height and float(selected["layer_height"]) != args.layer_height:
            raise ValueError("Slicer did not apply the requested layer height.")
        if args.walls and selected.get("wall_generator") != args.walls:
            raise ValueError("Slicer did not apply the requested wall generator.")
    return output, args.plate
