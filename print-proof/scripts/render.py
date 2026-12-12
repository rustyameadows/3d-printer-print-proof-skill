"""Blender worker. Run via proof.py. It consumes only numeric arrays and JSON."""

import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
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
    "pla":   (.335, .00, .085, .29, .0048),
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
        scale.inputs[1].default_value = (1.45, 56., 1.)
        link(coords.outputs["Vector"], scale.inputs[0])
        grain_node = node("TexNoise", -680, -190, "Nozzle striations")
        grain_node.inputs["Scale"].default_value = 1.
        grain_node.inputs["Detail"].default_value = 1.35
        grain_node.inputs["Roughness"].default_value = .49
        link(scale.outputs[0], grain_node.inputs["Vector"])
        lines = node("Bump", 40, -105, "Flow marks")
        lines.inputs["Distance"].default_value = .0027 if finish == "matte" else .0039
        lines.inputs["Strength"].default_value = .46
        link(grain_node.outputs["Fac"], lines.inputs["Height"])
        link(surface, lines.inputs["Normal"])
        # Broader, very shallow changes in sheen along the extrusion simulate
        # the slight drag of the nozzle. They do not move the centerline.
        drag = node("TexNoise", -680, -620, "Pressed surface")
        drag.inputs["Scale"].default_value = 4.0
        drag.inputs["Detail"].default_value = 2.
        link(coords.outputs["Vector"], drag.inputs["Vector"])
        broad = node("Bump", 30, -660, "Flow variation")
        broad.inputs["Distance"].default_value = .009
        broad.inputs["Strength"].default_value = .58
        link(drag.outputs["Fac"], broad.inputs["Height"])
        link(lines.outputs["Normal"], broad.inputs["Normal"])
        surface = broad.outputs["Normal"]
        polish = grain_node.outputs["Fac"]
        if finish == "pla":
            bsdf.subsurface_method = "BURLEY"
            bsdf.inputs["Subsurface Weight"].default_value = .035
            bsdf.inputs["Subsurface Scale"].default_value = .085
    link(surface, bsdf.inputs["Normal"])
    variation = node("MapRange", 35, 300, "Polish")
    variation.inputs["To Min"].default_value = rough - .12
    variation.inputs["To Max"].default_value = rough + .12
    link(polish, variation.inputs["Value"])
    link(variation.outputs[0], bsdf.inputs["Roughness"])
    return m


def item(name, data):
    ob = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def model(rows, cfg):
    mesh = bpy.data.meshes.new("Extrusion paths")
    v, q, t, slots, flow, tangent = sweep(rows, compact=len(rows) > 135_000)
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
        mesh.materials.append(material(f"Slot {i+1} / {finish} / {color}", color, finish))
    mesh.polygons.foreach_set("material_index", slots)
    mesh.polygons.foreach_set("use_smooth", np.ones(len(slots), dtype=bool))
    mesh.update(calc_edges=True)
    return item("Deposited layers", mesh)


def aim(o, target):
    o.rotation_euler = (Vector(target) - o.location).to_track_quat("-Z", "Y").to_euler()


def studio(cfg, bottom):
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = .001
    sun = cfg["look"] == "sunset"
    size = cfg["scale"]
    floor = bpy.data.meshes.new("Seamless backdrop")
    floor.from_pydata([(x*size, y*size, bottom - .01)
                       for x, y in [(-12, -12), (12, -12), (12, 12), (-12, 12)]],
                      [], [(0, 1, 2, 3)])
    item("Paper", floor)
    floor.materials.append(material("Backdrop", "#b3765b" if sun else "#506783", "paper"))
    scene.world = bpy.data.worlds.new("Surround")
    if bpy.app.version < (5, 0, 0):
        scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes.get("Background")
    bg.inputs[0].default_value = (.66, .76, 1., 1.)
    bg.inputs[1].default_value = .18 if sun else .24

    def light(name, at, power, shape, tint):
        l = bpy.data.lights.new(name, "AREA")
        l.shape = "RECTANGLE"
        l.size, l.size_y = [size * q for q in shape]
        l.energy = power * size**2
        l.color = tint
        ob = item(name, l)
        ob.location = Vector(at) * size + Vector((0, 0, cfg["mid"]))
        aim(ob, (0, 0, cfg["mid"]))

    if sun:
        light("Low sun", (-1.03, .44, .57), 44, (.15, .12), (1., .77, .52))
        light("Sky", (.42, -.21, 1.15), 11, (1.1, 1.3), (.72, .82, 1.))
        light("Rim", (.8, .86, .44), 8, (.7, .07), (1., .75, .5))
    else:
        light("West softbox", (-.92, .49, .53), 32, (.71, .27), (1., .90, .78))
        light("North strip", (.45, .86, .35), 9, (.84, .08), (.79, .885, 1.))
        light("Bounce", (.58, -.53, 1.1), 6., (.9, 1.), (.85, .90, 1.))
        light("Low strip", (-.73, -.61, .3), 1.9, (.74, .11), (1., .81, .65))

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
    scene.view_settings.exposure = -.32


def shot(name, cfg):
    # Use the same physical framing for each job in a comparison.
    size = cfg["scale"]
    w, d, h = cfg["bounds"]
    aspect = 1.55 if name == "detail" else 1.32
    if name == "detail":
        x, y, span = cfg["detail"]
        target = (x, y, cfg["focus"])
        az, tilt = -7, 42
    else:
        target = (0, 0, cfg["mid"])
        az, tilt = (-10, 31) if name == "hero" else (0, 0)
        a, b = map(math.radians, (abs(az), tilt))
        width = w * math.cos(a) + d * math.sin(a)
        height = (d * math.cos(a) + w * math.sin(a)) * math.cos(b) + h * math.sin(b)
        span = 1.10 * max(width, height * aspect)
    a, b = map(math.radians, (az, tilt))
    cam = bpy.data.cameras.new(name)
    distance = size * 4
    if name == "detail":
        # Focus on the deposited top of the feature with a macro lens.
        cam.lens = 123
        distance = span * cam.lens / cam.sensor_width
        cam.dof.use_dof = True
        cam.dof.focus_distance = distance
        cam.dof.aperture_fstop = max(.1, 3.5 / span)  # scene coordinates are mm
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


def main():
    source, config = sys.argv[sys.argv.index("--") + 1:]
    cfg = json.loads(Path(config).read_text(encoding="utf-8"))
    rows = np.load(source, allow_pickle=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ob = model(rows, cfg)
    studio(cfg, cfg["bottom"])
    scene = bpy.context.scene
    bpy.context.view_layer.objects.active = ob
    for name, output in cfg["shots"].items():
        shot(name, cfg)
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
