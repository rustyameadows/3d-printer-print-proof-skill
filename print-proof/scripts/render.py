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


# Roughness, metallic, clear coat, surface grain in mm. Art direction only.
FINISH = {
    "pla":   (.355, .02, .16, .008),
    "matte": (.555, .00, .02, .014),
    "silk":  (.265, .44, .26, .006),
    "paper": (.830, .00, .00, .039),
}


def material(name, color, finish):
    rough, metal, coat, grain = FINISH[finish]
    m = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        m.use_nodes = True
    m.diffuse_color = rgb(color)
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.location = (160, 240)
    for key, val in [("Base Color", m.diffuse_color), ("Roughness", rough),
                     ("Metallic", metal), ("IOR", 1.49), ("Coat Weight", coat),
                     ("Coat Roughness", .17)]:
        bsdf.inputs[key].default_value = val
    coord = nt.nodes.new("ShaderNodeTexCoord")
    coord.location = (-890, 120)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-660, 120)
    noise.inputs["Scale"].default_value = 5.1
    noise.inputs["Detail"].default_value = 2.5
    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.location = (-250, -80)
    bump.inputs["Strength"].default_value = .46
    bump.inputs["Distance"].default_value = grain
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    variation = nt.nodes.new("ShaderNodeMapRange")
    variation.location = (-260, 250)
    variation.inputs["To Min"].default_value = rough - .09
    variation.inputs["To Max"].default_value = rough + .09
    nt.links.new(noise.outputs["Fac"], variation.inputs["Value"])
    nt.links.new(variation.outputs[0], bsdf.inputs["Roughness"])
    return m


def item(name, data):
    ob = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def model(rows, cfg):
    mesh = bpy.data.meshes.new("Extrusion paths")
    v, q, t, slots = sweep(rows, compact=len(rows) > 150_000)
    mesh.vertices.add(len(v))
    mesh.vertices.foreach_set("co", v.ravel())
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
        light("West softbox", (-.88, .59, .70), 37, (.69, .48), (1., .885, .735))
        light("North strip", (.45, .86, .5), 11, (.88, .1), (.79, .885, 1.))
        light("Bounce", (.65, -.37, 1.1), 6.4, (.9, 1.), (.85, .90, 1.))
        light("Low strip", (-.73, -.61, .3), 1.9, (.74, .11), (1., .81, .65))

    scene.render.engine = "CYCLES"
    scene.cycles.samples = cfg["samples"]
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = .022
    scene.cycles.max_bounces = 5
    scene.cycles.sample_clamp_indirect = 4
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.use_stamp = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = -.32


def shot(name, cfg):
    # Orthographic projection keeps the same physical magnification across prints.
    size = cfg["scale"]
    w, d, h = cfg["bounds"]
    aspect = 1.55 if name == "detail" else 1.32
    if name == "detail":
        x, y, span = cfg["detail"]
        target = (x, y, cfg["focus"])
        az, tilt = -4, 33
    else:
        target = (0, 0, cfg["mid"])
        az, tilt = (-10, 31) if name == "hero" else (0, 0)
        a, b = map(math.radians, (abs(az), tilt))
        width = w * math.cos(a) + d * math.sin(a)
        height = (d * math.cos(a) + w * math.sin(a)) * math.cos(b) + h * math.sin(b)
        span = 1.10 * max(width, height * aspect)
    a, b = map(math.radians, (az, tilt))
    cam = bpy.data.cameras.new(name)
    cam.type = "ORTHO"
    cam.ortho_scale = span
    cam.clip_start, cam.clip_end = .001, size * 20
    o = item(name.title(), cam)
    offset = (math.sin(a) * math.sin(b), -math.cos(a) * math.sin(b), math.cos(b))
    o.location = Vector(target) + Vector(offset) * (size * 4)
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
