"""Blender worker. Run via proof.py. It consumes only numeric arrays and JSON."""

import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from beads import sweep


def rgb(value):
    channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(c / 12.92 if c <= .04045 else ((c + .055) / 1.055)**2.4
                 for c in channels) + (1.,)


# Roughness, metallic, coat, directional reflection, grain in mm.
# Visual starting points for opaque filament, independent of printer settings.
FINISH = {
    "pla":   (.34, .00, .042, .38, .005),
    "matte": (.535, .00, .018, .14, .0080),
    "silk":  (.265, .34, .19,  .55, .0033),
    "paper": (.850, .00, .00,  .00, .039),
}


def material(name, color, finish):
    rough, metal, coat, aniso, grain = FINISH[finish]
    m = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        m.use_nodes = True
    m.diffuse_color = rgb(color)
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.location = (400, 260)
    nt.nodes.get("Material Output").location = (750, 260)
    for key, val in [("Base Color", m.diffuse_color), ("Roughness", rough),
                     ("Metallic", metal), ("IOR", 1.47), ("Coat Weight", coat),
                     ("Coat Roughness", .215), ("Anisotropic", aniso)]:
        bsdf.inputs[key].default_value = val

    def node(kind, x, y, label):
        n = nt.nodes.new("ShaderNode" + kind)
        n.location = x, y
        n.label = label
        return n

    link = nt.links.new
    coord = node("TexCoord", -1170, 300, "Millimeters")
    noise = node("TexNoise", -920, 300, "Surface grain")
    noise.inputs["Scale"].default_value = 6.2 if finish == "paper" else 22
    noise.inputs["Detail"].default_value = 2.5
    link(coord.outputs["Object"], noise.inputs["Vector"])
    bump = node("Bump", -370, 240, "Fine grain")
    bump.inputs["Strength"].default_value = .46
    bump.inputs["Distance"].default_value = grain
    link(noise.outputs["Fac"], bump.inputs["Height"])
    surface = bump.outputs["Normal"]
    polish = noise.outputs["Fac"]
    if finish != "paper":
        # Follow the extrusion around corners. The texture varies quickly
        # across a path, slowly along it, and independently on adjacent runs.
        axis = node("Attribute", -210, -500, "Extrusion direction")
        axis.attribute_name = "tangent_mm"
        link(axis.outputs["Vector"], bsdf.inputs["Tangent"])
        coords = node("Attribute", -1170, -170, "Distance / width / strand")
        coords.attribute_name = "flow_mm"
        scale = node("VectorMath", -935, -170, "Lengthwise texture")
        scale.operation = "MULTIPLY"
        scale.inputs[1].default_value = (.72, 27., 1.)
        link(coords.outputs["Vector"], scale.inputs[0])
        grain_node = node("TexNoise", -680, -190, "Nozzle striations")
        grain_node.inputs["Scale"].default_value = 1.
        grain_node.inputs["Detail"].default_value = 1.35
        grain_node.inputs["Roughness"].default_value = .49
        link(scale.outputs[0], grain_node.inputs["Vector"])
        lines = node("Bump", 40, -105, "Flow marks")
        lines.inputs["Distance"].default_value = .003 if finish == "matte" else .009
        lines.inputs["Strength"].default_value = .46
        link(grain_node.outputs["Fac"], lines.inputs["Height"])
        link(surface, lines.inputs["Normal"])
        # Broader, very shallow changes in sheen along the extrusion simulate
        # the slight drag of the nozzle. They do not move the centerline.
        drag = node("TexNoise", -680, -620, "Pressed surface")
        drag.inputs["Scale"].default_value = 2.0
        drag.inputs["Detail"].default_value = 2.
        link(coords.outputs["Vector"], drag.inputs["Vector"])
        broad = node("Bump", 30, -660, "Flow variation")
        broad.inputs["Distance"].default_value = .034
        broad.inputs["Strength"].default_value = .58
        link(drag.outputs["Fac"], broad.inputs["Height"])
        link(lines.outputs["Normal"], broad.inputs["Normal"])
        surface = broad.outputs["Normal"]
        polish = drag.outputs["Fac"]
        if finish == "pla":
            bsdf.subsurface_method = "BURLEY"
            bsdf.inputs["Subsurface Weight"].default_value = .05
            bsdf.inputs["Subsurface Radius"].default_value = (1., .93, .82)
            bsdf.inputs["Subsurface Scale"].default_value = .115
    link(surface, bsdf.inputs["Normal"])
    variation = node("MapRange", 35, 300, "Polish")
    spread = .22 if finish == "pla" else .12
    variation.inputs["To Min"].default_value = rough - spread
    variation.inputs["To Max"].default_value = rough + spread
    link(polish, variation.inputs["Value"])
    link(variation.outputs[0], bsdf.inputs["Roughness"])
    return m


def item(name, data):
    ob = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def model(rows, cfg, materials=None, *, export=None):
    mesh = bpy.data.meshes.new("Extrusion paths")
    owners = [] if export else None
    data = sweep(rows, compact=cfg.get("compact", len(rows) > 135_000), owners=owners)
    v, q, t, slots, flow, tangent = data
    mesh.vertices.add(len(v))
    mesh.vertices.foreach_set("co", v.ravel())
    for name, coords in (("flow_mm", flow), ("tangent_mm", tangent)):
        attr = mesh.attributes.new(name, "FLOAT_VECTOR", "POINT")
        attr.data.foreach_set("vector", coords.ravel())
    mesh.loops.add(q.size + t.size)
    mesh.loops.foreach_set("vertex_index", np.concatenate([q.ravel(), t.ravel()]))
    mesh.polygons.add(len(slots))
    starts = np.concatenate([np.arange(0, q.size, 4, dtype="i4"),
                             q.size + np.arange(0, t.size, 3, dtype="i4")])
    mesh.polygons.foreach_set("loop_start", starts)
    for i, (color, finish) in enumerate(zip(cfg["colors"], cfg["finishes"])):
        mesh.materials.append(materials[i] if materials else
                              material(f"Slot {i+1} / {finish} / {color}", color, finish))
    mesh.polygons.foreach_set("material_index", slots)
    mesh.polygons.foreach_set("use_smooth", np.ones(len(slots), dtype=bool))
    mesh.update(calc_edges=True)
    if export:
        from camera import export_mesh
        export_mesh(*export, mesh, data, owners)
    return item("Deposited layers", mesh)


def aim(o, target):
    o.rotation_euler = (Vector(target) - o.location).to_track_quat("-Z", "Y").to_euler()


def studio(cfg, bottom):
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = .001
    sun = cfg["look"] == "sunset"
    paper = cfg["look"] == "paper"
    size = cfg["scale"]
    floor = bpy.data.meshes.new("Seamless backdrop")
    floor.from_pydata([(x*size, y*size, bottom - .01)
                       for x, y in [(-12, -12), (12, -12), (12, 12), (-12, 12)]],
                      [], [(0, 1, 2, 3)])
    item("Paper", floor)
    backdrop = "#D9CCBE" if paper else "#b3765b" if sun else "#506783"
    floor.materials.append(material("Backdrop", backdrop, "paper"))
    scene.world = bpy.data.worlds.new("Surround")
    if bpy.app.version < (5, 0, 0):
        scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes.get("Background")
    bg.inputs[0].default_value = (.66, .76, 1., 1.)
    bg.inputs[1].default_value = .18 if sun else .24

    lights = []

    def light(name, at, power, shape, tint):
        l = bpy.data.lights.new(name, "AREA")
        l.shape = "RECTANGLE"
        l.size, l.size_y = [size * q for q in shape]
        l.energy = power * size**2
        l.color = tint
        ob = item(name, l)
        lights.append((ob, Vector(at) * size))

    if paper:
        light("Side window", (.97, -.29, .66), 29, (.47, .40), (1., .89, .74))
        light("Rim strip", (-.74, .48, .52), 13, (.90, .26), (.73, .86, 1.))
        light("Bounce", (-.29, -1.03, .35), 6, (1., 1.), (.85, .88, 1.))
    elif sun:
        light("Low sun", (-1.03, .44, .57), 44, (.15, .12), (1., .77, .52))
        light("Sky", (.42, -.21, 1.15), 11, (1.1, 1.3), (.72, .82, 1.))
        light("Rim", (.8, .86, .44), 8, (.7, .07), (1., .75, .5))
    else:
        light("Window", (.99, .54, .55), 33, (.85, .54), (1., .865, .70))
        light("Sky strip", (-.26, .89, .62), 5, (.85, .14), (.61, .80, 1.))
        light("Bounce", (-.67, -.53, 1.1), 5., (1.1, 1.), (.81, .89, 1.))

    scene.render.engine = "CYCLES"
    scene.cycles.samples = cfg["samples"]
    scene.cycles.sample_clamp_indirect = 2.5
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = .022
    scene.cycles.max_bounces = 5
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.use_stamp = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = -.65 if paper else -.32 if sun else -.54
    # Some Linux builds ship Cycles without a denoiser. Use a small optical
    # low-pass filter in the Blender compositor on those builds.
    cycles = sys.modules.get("_cycles")
    if bpy.app.version >= (5, 0, 0) and not getattr(cycles, "with_openimagedenoise", True):
        tree = bpy.data.node_groups.new("Lens filter", "CompositorNodeTree")
        scene.compositing_node_group = tree
        tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        source = tree.nodes.new("CompositorNodeRLayers")
        blur = tree.nodes.new("CompositorNodeBlur")
        blur.inputs["Size"].default_value = (2., 2.)
        output = tree.nodes.new("NodeGroupOutput")
        source.location.x, output.location.x = -300, 300
        tree.links.new(source.outputs["Image"], blur.inputs["Image"])
        tree.links.new(blur.outputs["Image"], output.inputs["Image"])
    return lights


def shot(name, cfg, lights):
    # Use the same physical framing for each job in a comparison.
    size = cfg["scale"]
    w, d, h = cfg["bounds"]
    macro = name in cfg["macros"]
    aspect = cfg.get("aspect", 1.55 if macro else 1.32)
    if macro:
        frame = cfg["macros"][name]
        x, y, span = frame["detail"]
        target = (x, y, frame["focus"])
        az, elevation = frame["detail_angle"]
        tilt = 90 - elevation
    else:
        target = (0, 0, cfg["mid"])
        az, tilt = (-12, 60 if h > .38 * max(w, d) else 31) if name == "hero" else (0, 0)
        az, tilt = cfg.get("angle", (az, tilt))
        a, b = map(math.radians, (abs(az), tilt))
        width = w * math.cos(a) + d * math.sin(a)
        height = (d * math.cos(a) + w * math.sin(a)) * math.cos(b) + h * math.sin(b)
        span = 1.10 * max(width, height * aspect)
    a, b = map(math.radians, (az, tilt))
    # Keep the grazing angle and exposure consistent as the macro camera
    # travels around a print or moves out toward its edge.
    rotation = Matrix.Rotation(a if macro else 0., 3, "Z")
    for lamp, position in lights:
        lamp.location = rotation @ position + Vector(target)
        aim(lamp, target)
    cam = bpy.data.cameras.new(name)
    distance = size * 4
    if macro:
        # Focus on the selected point, including sidewalls below the rim.
        cam.lens = 123
        distance = span * cam.lens / cam.sensor_width
        cam.dof.use_dof = True
        cam.dof.focus_distance = distance
        # World units here are mm. Keep a sharp plane through the feature
        # and let the foreground fall away gently as the camera gets lower.
        cam.dof.aperture_fstop = max(.035, 1.36 / span)
        cam.dof.aperture_blades = 9
    else:
        cam.type = "ORTHO"
        cam.ortho_scale = span
    cam.clip_start, cam.clip_end = .001, max(size * 20, distance * 2)
    o = item(name.title(), cam)
    offset = (math.sin(a) * math.sin(b), -math.cos(a) * math.sin(b), math.cos(b))
    o.location = Vector(target) + Vector(offset) * distance
    aim(o, target)
    scene = bpy.context.scene
    scene.camera = o
    scene.render.resolution_x = cfg["pixels"]
    scene.render.resolution_y = round(cfg["pixels"] / aspect)
    return o


def nozzle(width):
    """Turn a small metal tip around Z. The bottom sits on the active bead."""
    profile = [(.45, 0), (.72, 0), (.8, .05), (3.95, 4.6), (4, 4.8),
               (4, 5.4), (3.94, 5.46), (3.94, 5.58), (4, 5.64), (4, 7), (5.3, 7.2), (5.3, 300)]
    n = 64
    verts = [(r*math.cos(t)*width, r*math.sin(t)*width, z*width)
             for r, z in profile for t in np.arange(n) * (2*math.pi/n)]
    faces = [(i+j, i+(j+1)%n, i+(j+1)%n+n, i+j+n)
             for i in range(0, len(verts)-n, n) for j in range(n)]
    mesh = bpy.data.meshes.new("Nozzle")
    mesh.from_pydata(verts, [], faces)
    for f in mesh.polygons:
        f.use_smooth = True
    metal = bpy.data.materials.new("Brushed bronze")
    if bpy.app.version < (5, 0, 0):
        metal.use_nodes = True
    bsdf = metal.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = rgb("#CCA57B")
    bsdf.inputs["Metallic"].default_value = .85
    bsdf.inputs["Roughness"].default_value = .27
    mesh.materials.append(metal)
    return item("Illustrative tip", mesh)


def movie(rows, cfg):
    from reel import timeline
    scene = bpy.context.scene
    job = cfg["reel"]
    if job.get("optics"):
        from camera import render_optics
        return render_optics(rows, cfg, model, rgb)
    lights = studio(cfg, cfg["bottom"])
    scene.render.use_persistent_data = True
    cfg["aspect"] = 16/9
    cfg["compact"] = len(rows) > 135_000
    materials = [material(f"Slot {i+1}", c, f)
                 for i, (c, f) in enumerate(zip(cfg["colors"], cfg["finishes"]))]
    tip = nozzle(float(np.median(rows[:, 6]))) if job["tip"] else None
    breaks = np.r_[0, np.flatnonzero(np.diff(rows[:, 0])) + 1]
    tall = cfg["bounds"][2] > .38 * max(cfg["bounds"][:2])
    detail = cfg["macros"].get("detail")
    fixed = 0
    active = None
    exposure = scene.view_settings.exposure
    plan = job.get("plan")
    takes = (("directed", 0, f["i"], f["xy"], None) for f in plan) if plan else timeline(rows, job["frames"])
    for frame, (name, t, i, xy, track) in enumerate(takes):
        # Cache completed layers. The live layer is swept again to include new contact.
        if name not in ("hero", "detail"):
            if active is not None:
                bpy.data.meshes.remove(active.data, do_unlink=True)
            layer = breaks[np.searchsorted(breaks, i, side="right") - 1]
            if layer > fixed:
                model(rows[fixed:layer], cfg, materials)
                fixed = layer
            current = rows[fixed:i+1].copy()
            current[-1, 4:6] = xy
            active = model(current, cfg, materials)
        if tip:
            tip.hide_render = track is None
            tip.location = (*xy, rows[i, 0])
        if plan:
            f = plan[frame]
            if tip:
                tip.hide_render = not f["tip"]
                tip.location.z += f["lift"]
            cfg["macros"][name] = dict(detail=[*f["target"][:2], f["span"]], focus=f["target"][2],
                                       detail_angle=[f["az"], f["el"]])
        elif track:
            _, _, heading, width = track
            az = heading - 12 + 20*t
            span = (28 - 6*t) * width
            offset = (.16*t - .025) * span * np.array([math.cos(math.radians(az)), math.sin(math.radians(az))])
            cfg["macros"][name] = dict(detail=[*(xy - offset), span], focus=rows[i, 0],
                                       detail_angle=[az, (23 if name == "first" else 39) + 5*t])
        elif name == "detail":
            x, y, span = detail["detail"]
            az, el = detail["detail_angle"]
            cfg["macros"][name] = dict(detail=[x, y, span*(1.08-.08*t)], focus=detail["focus"],
                                       detail_angle=[az-6+6*t, el])
        elif name == "build":
            cfg["angle"] = (26-12*t, (63 if tall else 49)-8*t)
        elif name == "finish":
            # Pull back from the same feature as the neighboring paths appear.
            x, y, span = cfg["macros"]["accent"]["detail"]
            field = min(span*(2.2+1.5*t), max(cfg["bounds"][:2])*(.65+.24*t))
            cfg["macros"][name] = dict(detail=[x, y, field], focus=rows[i, 0],
                                       detail_angle=[12-8*t, 63+10*t])
        else:
            cfg["angle"] = (-21+18*t, (66 if tall else 47)-16*t)
        cam = shot(name, cfg, lights)
        if plan:
            distance = f["span"] * f["lens"] / 36
            target = Vector(f["target"])
            cam.data.lens = f["lens"]
            cam.location = target + (cam.location - target).normalized() * distance
            cam.data.clip_end = max(cfg["scale"]*20, distance*2)
            # A look-at rotation loses heading at the pole. Use the full basis
            # even at 90 degrees to keep an overhead move continuous.
            basis = (Matrix.Rotation(math.radians(f["az"]), 3, "Z")
                     @ Matrix.Rotation(math.radians(90 - f["el"]), 3, "X")
                     @ Matrix.Rotation(math.radians(f["roll"]), 3, "Z"))
            cam.rotation_euler = basis.to_euler()
            cam.data.dof.focus_distance = distance + f["focus"]
            cam.data.dof.use_dof = f["dof"] > 0
            if f["dof"]:
                cam.data.dof.aperture_fstop = f["lens"]*.001 / (2*f["span"]*f["dof"])
            key = lights[0][1]
            rotation = Matrix.Rotation(f["light"] - math.atan2(key.y, key.x), 3, "Z")
            for lamp, position in lights:
                lamp.location = rotation @ position + target
                aim(lamp, target)
            scene.view_settings.exposure = exposure + math.log2(f["gain"])
        scene.render.resolution_y = 2*round(cfg["pixels"]*9/32)
        scene.render.filepath = str(Path(job["folder"]) / f"{frame:06}.png")
        bpy.ops.render.render(write_still=True)
        bpy.data.cameras.remove(cam.data, do_unlink=True)


def main():
    source, config = sys.argv[sys.argv.index("--") + 1:]
    cfg = json.loads(Path(config).read_text(encoding="utf-8"))
    rows = np.load(source, allow_pickle=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if cfg.get("reel"):
        return movie(rows, cfg)
    ob = model(rows, cfg)
    lights = studio(cfg, cfg["bottom"])
    scene = bpy.context.scene
    bpy.context.view_layer.objects.active = ob
    for name, output in cfg["shots"].items():
        shot(name, cfg, lights)
        scene.render.filepath = output
        bpy.ops.render.render(write_still=True)
    if cfg["blend"]:
        scene.render.filepath = f"//{Path(cfg['blend']).stem}-rerender.png"
        scene["Proof label"] = cfg["label"]
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.clip_end = max(3000., cfg["scale"] * 20)
                space.region_3d.view_perspective = "CAMERA"
                space.overlay.show_overlays = False
                space.shading.color_type = "MATERIAL"
        scene.render.use_file_extension = True
        bpy.ops.wm.save_as_mainfile(filepath=cfg["blend"], compress=True)


if __name__ == "__main__":
    main()
