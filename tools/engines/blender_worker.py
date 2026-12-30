"""
Blender 4.2 LTS ArchViz Photorealistic Cycles CPU Worker:
  - 2K CC0 Daylight Sky HDRI (or Nishita physical sky fallback) + Window Light Portal + soft morning sunbeam
  - 2K CC0 PBR Normal/Roughness maps (woven linen fabric, painted wall plaster, natural stone)
  - Grounded Ambient Occlusion contact shadows on walls, floors, and furniture
  - Sculpted soft cushions with organic fabric displacement & pinched square throw pillows
  - Strict Architectural 2-Point Perspective Camera (zero tilted verticals via Shift Y!)
  - Blender Compositor with subtle Fog Glow around sunlit window & kitchen LED strip
  - Intel OpenImageDenoise (RGB_ALBEDO_NORMAL) + Adaptive Sampling + AgX Filmic
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Vector

_GLB_MODE = False


def tag_mesh(obj, kind: str, entity_id: str, slot: str = "", mat_id: str = "") -> None:
    """Attach semantic metadata exported into glTF node.extras for interactive 3D picking."""
    if obj is None:
        return
    obj["hf_kind"] = str(kind)
    obj["hf_id"] = str(entity_id)
    obj["hf_slot"] = str(slot)
    obj["hf_mat_id"] = str(mat_id)


def parse_job_path() -> Path:
    argv = sys.argv
    if "--" not in argv:
        raise RuntimeError("Missing '-- <job.json>' argument")
    return Path(argv[argv.index("--") + 1]).resolve()


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def hex_to_linear_rgba(hex_color: str) -> tuple[float, float, float, float]:
    h = hex_color.lstrip("#")
    vals = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
    return (lin[0], lin[1], lin[2], 1.0)


# ------------------------- Geometry & Organic Softness Helpers -------------------------

def add_bevel(obj, width: float = 0.004, segments: int = 2, angle_limit_deg: float = 30.0) -> None:
    mod = obj.modifiers.new(name="Bevel", type="BEVEL")
    mod.width = width
    mod.segments = segments
    mod.limit_method = "ANGLE"
    mod.angle_limit = math.radians(angle_limit_deg)
    mod.use_clamp_overlap = True


def add_subsurf(obj, levels: int = 2) -> None:
    eff_levels = min(levels, 1) if _GLB_MODE else levels
    if eff_levels <= 0:
        return
    mod = obj.modifiers.new(name="Subsurf", type="SUBSURF")
    mod.levels = eff_levels
    mod.render_levels = eff_levels


def add_organic_softness(obj, strength: float = 0.0045, noise_scale: float = 0.42) -> None:
    """Add gentle human-scale fabric fullness & micro-wrinkle displacement to subdivided cushions."""
    tex_name = f"SoftTex_{obj.name}"
    tex = bpy.data.textures.new(tex_name, type="CLOUDS")
    tex.noise_scale = noise_scale
    tex.noise_depth = 2
    disp = obj.modifiers.new(name="FabricFullness", type="DISPLACE")
    disp.texture = tex
    disp.texture_coords = "OBJECT"
    disp.strength = strength
    disp.mid_level = 0.5


def shade_smooth(obj) -> None:
    if obj.type != "MESH" or not obj.data:
        return
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()


def assign_mat(obj, mat) -> None:
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)


def link_obj(obj, collection) -> None:
    collection.objects.link(obj)


def make_box(
    name: str,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat,
    col,
    rot_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    bevel_w: float = 0.004,
    bevel_seg: int = 2,
    subsurf: int = 0,
    uv_tile: tuple[float, float] = (1.0, 1.0),
):
    sx, sy, sz = size
    if sx <= 1e-4 or sy <= 1e-4 or sz <= 1e-4:
        return None
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)

    uv_layer = bm.loops.layers.uv.new("UVMap")
    tu = max(uv_tile[0], 1e-4)
    tv = max(uv_tile[1], 1e-4)
    for face in bm.faces:
        n = face.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for loop in face.loops:
            co = loop.vert.co
            if az >= ax and az >= ay:
                u, v = (co.x + sx * 0.5) / tu, (co.y + sy * 0.5) / tv
            elif ax >= ay:
                u, v = (co.y + sy * 0.5) / tu, (co.z + sz * 0.5) / tv
            else:
                u, v = (co.x + sx * 0.5) / tu, (co.z + sz * 0.5) / tv
            loop[uv_layer].uv = (u, v)

    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = center
    obj.rotation_euler = rot_euler
    assign_mat(obj, mat)
    link_obj(obj, col)

    if bevel_w > 0:
        add_bevel(obj, width=min(bevel_w, min(sx, sy, sz) * 0.35), segments=bevel_seg)
    if subsurf > 0:
        add_subsurf(obj, levels=subsurf)
        shade_smooth(obj)
    elif bevel_w > 0:
        shade_smooth(obj)
        wn = obj.modifiers.new(name="WeightedNormal", type="WEIGHTED_NORMAL")
        wn.keep_sharp = False
    return obj


def make_soft_cushion(
    name: str,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat,
    col,
    rot_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    bevel_frac: float = 0.22,
    subsurf: int = 2,
    puff: float = 0.06,
    wrinkle: float = 0.0045,
):
    sx, sy, sz = size
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
    for v in bm.verts:
        nx, ny, nz = v.co.x * 2.0, v.co.y * 2.0, v.co.z * 2.0
        dome_x = max(0.0, 1.0 - ny * ny) * max(0.0, 1.0 - nz * nz)
        dome_y = max(0.0, 1.0 - nx * nx) * max(0.0, 1.0 - nz * nz)
        dome_z = max(0.0, 1.0 - nx * nx) * max(0.0, 1.0 - ny * ny)
        v.co.x = v.co.x * sx * (1.0 + puff * dome_x)
        v.co.y = v.co.y * sy * (1.0 + puff * dome_y)
        v.co.z = v.co.z * sz * (1.0 + puff * 1.45 * dome_z)

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for face in bm.faces:
        n = face.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for loop in face.loops:
            co = loop.vert.co
            if az >= ax and az >= ay:
                loop[uv_layer].uv = (co.x / 0.30, co.y / 0.30)
            elif ax >= ay:
                loop[uv_layer].uv = (co.y / 0.30, co.z / 0.30)
            else:
                loop[uv_layer].uv = (co.x / 0.30, co.z / 0.30)

    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = center
    obj.rotation_euler = rot_euler
    assign_mat(obj, mat)
    link_obj(obj, col)

    add_bevel(obj, width=min(min(sx, sy, sz) * bevel_frac, 0.028), segments=2)
    if subsurf > 0:
        add_subsurf(obj, levels=subsurf)
    if wrinkle > 0:
        add_organic_softness(obj, strength=wrinkle, noise_scale=0.38)
    shade_smooth(obj)
    return obj


def make_throw_pillow(
    name: str,
    center: tuple[float, float, float],
    width: float,
    height: float,
    thickness: float,
    mat,
    col,
    rot_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
):
    """Build a realistic pinched-corner plush ArchViz throw pillow (NEVER a rectangular brick!)."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=4, use_grid_fill=True)
    for v in bm.verts:
        nx = v.co.x * 2.0  # [-1, 1] width
        ny = v.co.y * 2.0  # [-1, 1] thickness
        nz = v.co.z * 2.0  # [-1, 1] height
        # Pinch thickness tightly toward perimeter & flare corners gently outward like sewn pillow seams!
        edge_fade = max(0.0, (1.0 - nx * nx) * (1.0 - nz * nz))
        plump = 0.14 + 0.86 * (edge_fade ** 0.55)
        corner_flare = 1.0 + 0.09 * (nx * nx) * (nz * nz)
        # Subtle natural top slouch
        slouch_y = -0.025 * max(0.0, nz) * (1.0 - abs(nx) * 0.5)
        v.co.x = v.co.x * width * corner_flare
        v.co.z = v.co.z * height * corner_flare
        v.co.y = v.co.y * thickness * plump + slouch_y

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for face in bm.faces:
        for loop in face.loops:
            co = loop.vert.co
            loop[uv_layer].uv = (co.x / 0.28 + 0.5, co.z / 0.28 + 0.5)

    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = center
    obj.rotation_euler = rot_euler
    assign_mat(obj, mat)
    link_obj(obj, col)
    add_subsurf(obj, levels=2)
    add_organic_softness(obj, strength=0.0055, noise_scale=0.28)
    shade_smooth(obj)
    return obj


def make_cylinder(
    name: str,
    bottom_center: tuple[float, float, float],
    r_bottom: float,
    r_top: float,
    height: float,
    mat,
    col,
    segments: int = 24,
    rot_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=r_bottom, radius2=r_top, depth=height)
    bmesh.ops.translate(bm, vec=(0.0, 0.0, height * 0.5), verts=bm.verts)
    uv_layer = bm.loops.layers.uv.new("UVMap")
    r_ref = max(r_bottom, r_top, 1e-4)
    h_ref = max(height, 1e-4)
    for face in bm.faces:
        if abs(face.normal.z) > 0.7:
            for loop in face.loops:
                co = loop.vert.co
                loop[uv_layer].uv = (co.x / (2.0 * r_ref) + 0.5, co.y / (2.0 * r_ref) + 0.5)
        else:
            for loop in face.loops:
                co = loop.vert.co
                u = (math.atan2(co.y, co.x) / (2.0 * math.pi)) + 0.5
                v = co.z / h_ref
                loop[uv_layer].uv = (u, v)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = bottom_center
    obj.rotation_euler = rot_euler
    assign_mat(obj, mat)
    link_obj(obj, col)
    shade_smooth(obj)
    return obj


def make_cylinder_between(
    name: str,
    p_bot: tuple[float, float, float],
    p_top: tuple[float, float, float],
    r_bottom: float,
    r_top: float,
    mat,
    col,
    segments: int = 22,
):
    """Build a tapered leg connecting two exact 3D points (immune to Euler rotation-order bugs!)."""
    vb = Vector(p_bot)
    vt = Vector(p_top)
    dv = vt - vb
    length = dv.length
    if length < 1e-4:
        return None
    rot = dv.normalized().to_track_quat("Z", "Y").to_euler()
    return make_cylinder(name, tuple(vb), r_bottom, r_top, length, mat, col, segments=segments, rot_euler=tuple(rot))


def make_draped_curtain(
    name: str,
    origin_world: Vector,
    u_vec: Vector,
    n_vec: Vector,
    width: float,
    height: float,
    mat,
    col,
    folds: int = 7,
    depth: float = 0.065,
):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    nx = max(28, folds * 8)
    nz = 12
    grid = []
    for iz in range(nz + 1):
        fz = iz / nz
        z = fz * height
        amp = depth * (0.72 + 0.38 * (1.0 - fz))
        row = []
        for ix in range(nx + 1):
            fx = ix / nx
            s = fx * width
            # Asymmetric organic pleat spacing for natural realism
            wave = (math.sin(fx * folds * math.pi * 2.0) + 0.18 * math.sin(fx * folds * math.pi * 4.0 + 0.7)) * amp * 0.45
            p = origin_world + u_vec * s + n_vec * wave + Vector((0.0, 0.0, z))
            row.append(bm.verts.new(p))
        grid.append(row)

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for iz in range(nz):
        for ix in range(nx):
            f = bm.faces.new((grid[iz][ix], grid[iz][ix + 1], grid[iz + 1][ix + 1], grid[iz + 1][ix]))
            for loop in f.loops:
                v = loop.vert.co
                loop[uv_layer].uv = ((v.x + v.y) * 2.5, v.z * 2.5)

    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    assign_mat(obj, mat)
    link_obj(obj, col)
    sol = obj.modifiers.new(name="Solidify", type="SOLIDIFY")
    sol.thickness = 0.004
    add_subsurf(obj, levels=1)
    shade_smooth(obj)
    return obj


# ------------------------- Rich PBR Materials + Grounded Contact AO -------------------------

def _wire_ao_multiply(nt, base_color_socket_or_rgba, ao_distance: float = 0.38, ao_strength: float = 0.28, target_input=None):
    """Multiply subtle Ambient Occlusion into Base Color for grounded photographic contact shadows."""
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 4
    ao.inputs["Distance"].default_value = ao_distance

    # Map AO [0..1] -> [1 - ao_strength .. 1.0] so corners get soft natural shading without turning black
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.inputs["From Min"].default_value = 0.0
    ramp.inputs["From Max"].default_value = 1.0
    ramp.inputs["To Min"].default_value = max(0.45, 1.0 - ao_strength)
    ramp.inputs["To Max"].default_value = 1.0
    nt.links.new(ao.outputs["AO"], ramp.inputs["Value"])

    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 1.0
    if isinstance(base_color_socket_or_rgba, tuple):
        mix.inputs["A"].default_value = base_color_socket_or_rgba
    else:
        nt.links.new(base_color_socket_or_rgba, mix.inputs["A"])
    nt.links.new(ramp.outputs["Result"], mix.inputs["B"])
    if target_input is not None:
        nt.links.new(mix.outputs["Result"], target_input)
    return mix.outputs["Result"]


def _wire_normal_map(nt, img_path: str, vec_socket, strength: float, bsdf_normal_input):
    img = bpy.data.images.load(img_path, check_existing=True)
    img.colorspace_settings.name = "Non-Color"
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(vec_socket, tex.inputs["Vector"])
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.inputs["Strength"].default_value = strength
    nt.links.new(tex.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf_normal_input)


def _wire_roughness_map(nt, img_path: str, vec_socket, r_min: float, r_max: float, bsdf_rough_input):
    img = bpy.data.images.load(img_path, check_existing=True)
    img.colorspace_settings.name = "Non-Color"
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(vec_socket, tex.inputs["Vector"])
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = 1.0
    mr.inputs["To Min"].default_value = r_min
    mr.inputs["To Max"].default_value = r_max
    nt.links.new(tex.outputs["Color"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], bsdf_rough_input)


def build_materials(room: dict, tex_files: dict[str, dict], shared_pbr: dict[str, str], glb_mode: bool = False) -> dict[str, bpy.types.Material]:
    mats: dict[str, bpy.types.Material] = {}

    specs = dict(room["materials"])
    defaults = {
        "metal_black": {"id": "metal_black", "name": "Black metal", "kind": "metal", "base_color_hex": "#1D1F24", "roughness": 0.30, "metallic": 0.80},
        "door_white_enamel": {"id": "door_white_enamel", "name": "White enamel", "kind": "paint", "base_color_hex": "#F1F1ED", "roughness": 0.30, "metallic": 0.0},
        "fabric_curtain_linen": {"id": "fabric_curtain_linen", "name": "Linen curtain", "kind": "fabric", "base_color_hex": "#D8D2C8", "roughness": 0.92, "metallic": 0.0},
        "ceiling_matte_white": {"id": "ceiling_matte_white", "name": "Matte ceiling", "kind": "paint", "base_color_hex": "#F4F4F1", "roughness": 0.88, "metallic": 0.0},
        "glass_arch": {"id": "glass_arch", "name": "Architectural glass", "kind": "glass", "base_color_hex": "#FFFFFF", "roughness": 0.02, "metallic": 0.0},
        "warm_led_strip": {"id": "warm_led_strip", "name": "Warm LED", "kind": "paint", "base_color_hex": "#FFE4BC", "roughness": 0.2, "metallic": 0.0},
    }
    for k, v in defaults.items():
        specs.setdefault(k, v)

    for mid, ms in specs.items():
        mat = bpy.data.materials.new(name=mid)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()

        out = nt.nodes.new("ShaderNodeOutputMaterial")
        kind = ms["kind"]

        # Fast glTF-2.0 compliant PBR materials for interactive 60 FPS WebGL walkthrough
        if glb_mode:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
            rgba = hex_to_linear_rgba(ms["base_color_hex"])
            if kind == "glass" or mid == "glass_arch":
                if "glass_block" in mid:
                    bsdf.inputs["Base Color"].default_value = rgba
                    bsdf.inputs["Roughness"].default_value = 0.14
                    bsdf.inputs["Alpha"].default_value = 0.84
                    if "Emission Color" in bsdf.inputs:
                        bsdf.inputs["Emission Color"].default_value = (1.0, 0.92, 0.78, 1.0)
                        bsdf.inputs["Emission Strength"].default_value = 0.55
                    mat.blend_method = "BLEND"
                else:
                    bsdf.inputs["Base Color"].default_value = (0.78, 0.88, 0.96, 1.0)
                    bsdf.inputs["Roughness"].default_value = 0.08
                    bsdf.inputs["Alpha"].default_value = 0.16
                    mat.blend_method = "BLEND"
                mats[mid] = mat
                continue
            if mid == "warm_led_strip" or mid.startswith("emissive_") or mid.startswith("lightbox_"):
                tinfo = tex_files.get(mid)
                if tinfo and tinfo.get("albedo") and Path(tinfo["albedo"]).exists():
                    img = bpy.data.images.load(tinfo["albedo"], check_existing=True)
                    tc = nt.nodes.new("ShaderNodeTexCoord")
                    img_node = nt.nodes.new("ShaderNodeTexImage")
                    img_node.image = img
                    nt.links.new(tc.outputs["UV"], img_node.inputs["Vector"])
                    nt.links.new(img_node.outputs["Color"], bsdf.inputs["Base Color"])
                    if "Emission Color" in bsdf.inputs:
                        nt.links.new(img_node.outputs["Color"], bsdf.inputs["Emission Color"])
                        bsdf.inputs["Emission Strength"].default_value = 0.75
                else:
                    col_em = (1.0, 0.90, 0.72, 1.0) if mid == "warm_led_strip" else rgba
                    bsdf.inputs["Base Color"].default_value = col_em
                    if "Emission Color" in bsdf.inputs:
                        bsdf.inputs["Emission Color"].default_value = col_em
                        bsdf.inputs["Emission Strength"].default_value = 1.6
                mats[mid] = mat
                continue
            bsdf.inputs["Roughness"].default_value = float(ms.get("roughness", 0.55))
            bsdf.inputs["Metallic"].default_value = float(ms.get("metallic", 0.0))
            tinfo = tex_files.get(mid)
            tc = nt.nodes.new("ShaderNodeTexCoord")
            if tinfo and tinfo.get("albedo") and Path(tinfo["albedo"]).exists():
                img = bpy.data.images.load(tinfo["albedo"], check_existing=True)
                img_node = nt.nodes.new("ShaderNodeTexImage")
                img_node.image = img
                nt.links.new(tc.outputs["UV"], img_node.inputs["Vector"])
                # Tint neutral woven fabric albedo cleanly to target color when fabric
                if kind == "fabric" and mid not in ("fabric_pouf_graphic",):
                    mix_t = nt.nodes.new("ShaderNodeMix")
                    mix_t.data_type = "RGBA"
                    mix_t.blend_type = "MULTIPLY"
                    mix_t.inputs["Factor"].default_value = 0.88
                    nt.links.new(img_node.outputs["Color"], mix_t.inputs["A"])
                    mix_t.inputs["B"].default_value = rgba
                    nt.links.new(mix_t.outputs["Result"], bsdf.inputs["Base Color"])
                else:
                    nt.links.new(img_node.outputs["Color"], bsdf.inputs["Base Color"])
            else:
                bsdf.inputs["Base Color"].default_value = rgba
            # Export real PBR Normal + Roughness maps directly into glTF 2.0 so WebGL looks photorealistic!
            if tinfo and tinfo.get("normal") and Path(tinfo["normal"]).exists():
                n_str = 0.55 if kind == "fabric" else (0.28 if kind in ("plaster", "paint") else 0.40)
                _wire_normal_map(nt, tinfo["normal"], tc.outputs["UV"], n_str, bsdf.inputs["Normal"])
            if tinfo and tinfo.get("roughness") and Path(tinfo["roughness"]).exists():
                r_img = bpy.data.images.load(tinfo["roughness"], check_existing=True)
                r_img.colorspace_settings.name = "Non-Color"
                r_tex = nt.nodes.new("ShaderNodeTexImage")
                r_tex.image = r_img
                nt.links.new(tc.outputs["UV"], r_tex.inputs["Vector"])
                nt.links.new(r_tex.outputs["Color"], bsdf.inputs["Roughness"])
            mats[mid] = mat
            continue

        # Backlit textured glass-block shader (e.g., illuminated glass-block reception counter!)
        if "glass_block" in mid:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            rgba = hex_to_linear_rgba(ms["base_color_hex"])
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Roughness"].default_value = 0.14
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.85
                bsdf.inputs["Coat Roughness"].default_value = 0.06
            if "Transmission Weight" in bsdf.inputs:
                bsdf.inputs["Transmission Weight"].default_value = 0.32
            if "Emission Color" in bsdf.inputs:
                bsdf.inputs["Emission Color"].default_value = (1.0, 0.90, 0.72, 1.0)
                bsdf.inputs["Emission Strength"].default_value = 1.35
            tc = nt.nodes.new("ShaderNodeTexCoord")
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 42.0
            noise.inputs["Detail"].default_value = 5.0
            nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
            bump = nt.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = 0.24
            bump.inputs["Distance"].default_value = 0.008
            nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
            mats[mid] = mat
            continue

        # Shadow-transparent architectural glass (transmits 100% daylight & sun, zero caustic noise, zero backfacing TIR!)
        if kind == "glass" or mid == "glass_arch":
            lp = nt.nodes.new("ShaderNodeLightPath")
            geom_n = nt.nodes.new("ShaderNodeNewGeometry")
            transp = nt.nodes.new("ShaderNodeBsdfTransparent")
            glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
            glossy.inputs["Roughness"].default_value = 0.02
            fresnel = nt.nodes.new("ShaderNodeFresnel")
            fresnel.inputs["IOR"].default_value = 1.45
            # Zero reflection on backfacing pane surface prevents fake total internal reflection (>43.6 deg) on thin glass boxes!
            inv_bf = nt.nodes.new("ShaderNodeMath")
            inv_bf.operation = "SUBTRACT"
            inv_bf.inputs[0].default_value = 1.0
            nt.links.new(geom_n.outputs["Backfacing"], inv_bf.inputs[1])
            mul_f = nt.nodes.new("ShaderNodeMath")
            mul_f.operation = "MULTIPLY"
            nt.links.new(fresnel.outputs["Fac"], mul_f.inputs[0])
            nt.links.new(inv_bf.outputs["Value"], mul_f.inputs[1])
            clamp_f = nt.nodes.new("ShaderNodeMapRange")
            clamp_f.clamp = True
            clamp_f.inputs["From Min"].default_value = 0.0
            clamp_f.inputs["From Max"].default_value = 1.0
            clamp_f.inputs["To Min"].default_value = 0.0
            clamp_f.inputs["To Max"].default_value = 0.28
            nt.links.new(mul_f.outputs["Value"], clamp_f.inputs["Value"])
            mix_g = nt.nodes.new("ShaderNodeMixShader")
            mix_s = nt.nodes.new("ShaderNodeMixShader")
            nt.links.new(clamp_f.outputs["Result"], mix_g.inputs["Fac"])
            nt.links.new(transp.outputs["BSDF"], mix_g.inputs[1])
            nt.links.new(glossy.outputs["BSDF"], mix_g.inputs[2])
            nt.links.new(lp.outputs["Is Shadow Ray"], mix_s.inputs["Fac"])
            nt.links.new(mix_g.outputs["Shader"], mix_s.inputs[1])
            nt.links.new(transp.outputs["BSDF"], mix_s.inputs[2])
            nt.links.new(mix_s.outputs["Shader"], out.inputs["Surface"])
            mats[mid] = mat
            continue

        if mid == "warm_led_strip" or mid.startswith("emissive_"):
            em = nt.nodes.new("ShaderNodeEmission")
            if mid == "warm_led_strip":
                em.inputs["Color"].default_value = (1.0, 0.82, 0.56, 1.0)
                em.inputs["Strength"].default_value = 11.0
            else:
                em.inputs["Color"].default_value = hex_to_linear_rgba(ms["base_color_hex"])
                em.inputs["Strength"].default_value = 9.0 if "red" in mid else 6.0
            nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
            mats[mid] = mat
            continue

        if mid.startswith("lightbox_"):
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.inputs["Roughness"].default_value = 0.22
            tinfo = tex_files.get(mid)
            if tinfo and tinfo.get("albedo") and Path(tinfo["albedo"]).exists():
                img = bpy.data.images.load(tinfo["albedo"], check_existing=True)
                tc = nt.nodes.new("ShaderNodeTexCoord")
                img_node = nt.nodes.new("ShaderNodeTexImage")
                img_node.image = img
                nt.links.new(tc.outputs["UV"], img_node.inputs["Vector"])
                nt.links.new(img_node.outputs["Color"], bsdf.inputs["Base Color"])
                if "Emission Color" in bsdf.inputs:
                    nt.links.new(img_node.outputs["Color"], bsdf.inputs["Emission Color"])
                    bsdf.inputs["Emission Strength"].default_value = 1.55
            else:
                rgba_lb = hex_to_linear_rgba(ms["base_color_hex"])
                bsdf.inputs["Base Color"].default_value = rgba_lb
                if "Emission Color" in bsdf.inputs:
                    bsdf.inputs["Emission Color"].default_value = rgba_lb
                    bsdf.inputs["Emission Strength"].default_value = 1.55
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
            mats[mid] = mat
            continue

        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

        rgba = hex_to_linear_rgba(ms["base_color_hex"])
        rough = float(ms.get("roughness", 0.55))
        metal = float(ms.get("metallic", 0.0))
        bsdf.inputs["Roughness"].default_value = rough
        bsdf.inputs["Metallic"].default_value = metal

        tc = nt.nodes.new("ShaderNodeTexCoord")
        tinfo = tex_files.get(mid)

        if tinfo and tinfo.get("albedo") and Path(tinfo["albedo"]).exists():
            img = bpy.data.images.load(tinfo["albedo"], check_existing=True)
            img_node = nt.nodes.new("ShaderNodeTexImage")
            img_node.image = img
            nt.links.new(tc.outputs["UV"], img_node.inputs["Vector"])
            # For tinted fabrics (e.g. neutral linen/mesh tinted to warm greige or charcoal), multiply with base_color_hex!
            color_src = img_node.outputs["Color"]
            if kind == "fabric" and mid not in ("fabric_pouf_graphic",):
                mix_f = nt.nodes.new("ShaderNodeMix")
                mix_f.data_type = "RGBA"
                mix_f.blend_type = "MULTIPLY"
                mix_f.inputs["Factor"].default_value = 0.88
                nt.links.new(img_node.outputs["Color"], mix_f.inputs["A"])
                mix_f.inputs["B"].default_value = rgba
                color_src = mix_f.outputs["Result"]
                if "Sheen Weight" in bsdf.inputs:
                    bsdf.inputs["Sheen Weight"].default_value = 0.30
                    bsdf.inputs["Sheen Roughness"].default_value = 0.55
            # Grounded AO contact shadows on all textured surfaces!
            _wire_ao_multiply(nt, color_src, ao_distance=0.36, ao_strength=0.28, target_input=bsdf.inputs["Base Color"])

            if tinfo.get("normal") and Path(tinfo["normal"]).exists():
                n_str = 0.55 if kind == "fabric" else (0.24 if kind in ("plaster", "paint") else 0.38)
                _wire_normal_map(nt, tinfo["normal"], tc.outputs["UV"], n_str, bsdf.inputs["Normal"])
            elif tinfo.get("bump") and Path(tinfo["bump"]).exists():
                b_img = bpy.data.images.load(tinfo["bump"], check_existing=True)
                b_img.colorspace_settings.name = "Non-Color"
                b_node = nt.nodes.new("ShaderNodeTexImage")
                b_node.image = b_img
                nt.links.new(tc.outputs["UV"], b_node.inputs["Vector"])
                bump = nt.nodes.new("ShaderNodeBump")
                bump.inputs["Strength"].default_value = float(tinfo.get("bump_strength", 0.16))
                bump.inputs["Distance"].default_value = 0.004
                nt.links.new(b_node.outputs["Color"], bump.inputs["Height"])
                nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
            elif kind == "wood_plank":
                bump = nt.nodes.new("ShaderNodeBump")
                bump.inputs["Strength"].default_value = 0.075
                bump.inputs["Distance"].default_value = 0.003
                nt.links.new(img_node.outputs["Color"], bump.inputs["Height"])
                nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

            if tinfo.get("roughness") and Path(tinfo["roughness"]).exists():
                r_lo = max(0.08, rough - 0.22)
                r_hi = min(0.96, rough + 0.22)
                _wire_roughness_map(nt, tinfo["roughness"], tc.outputs["UV"], r_lo, r_hi, bsdf.inputs["Roughness"])
            elif kind == "wood_plank":
                rmap = nt.nodes.new("ShaderNodeMapRange")
                rmap.inputs["To Min"].default_value = max(0.20, rough - 0.12)
                rmap.inputs["To Max"].default_value = min(0.75, rough + 0.14)
                nt.links.new(img_node.outputs["Color"], rmap.inputs["Value"])
                nt.links.new(rmap.outputs["Result"], bsdf.inputs["Roughness"])

            if kind in ("tile_octagon", "tile_pattern"):
                bsdf.inputs["Roughness"].default_value = 0.36
                if "Coat Weight" in bsdf.inputs:
                    bsdf.inputs["Coat Weight"].default_value = 0.18
                    bsdf.inputs["Coat Roughness"].default_value = 0.22
            elif kind == "matte_laminate" and "leather" in mid and "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.22
                bsdf.inputs["Coat Roughness"].default_value = 0.28
        else:
            if kind == "fabric":
                bsdf.inputs["Roughness"].default_value = max(0.84, rough)
                if "Sheen Weight" in bsdf.inputs:
                    bsdf.inputs["Sheen Weight"].default_value = 0.28
                    bsdf.inputs["Sheen Roughness"].default_value = 0.55
                    if "Sheen Tint" in bsdf.inputs:
                        bsdf.inputs["Sheen Tint"].default_value = rgba
                # Real 2K CC0 woven linen Normal + Roughness maps tiled cleanly via UV!
                mp = nt.nodes.new("ShaderNodeMapping")
                mp.inputs["Scale"].default_value = (2.2, 2.2, 2.2)
                nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
                if "pbr_linen_normal_2k" in shared_pbr:
                    _wire_normal_map(nt, shared_pbr["pbr_linen_normal_2k"], mp.outputs["Vector"], 0.45, bsdf.inputs["Normal"])
                if "pbr_linen_roughness_2k" in shared_pbr:
                    _wire_roughness_map(nt, shared_pbr["pbr_linen_roughness_2k"], mp.outputs["Vector"], 0.78, 0.96, bsdf.inputs["Roughness"])
                # Translucent linen softness on curtains!
                _wire_ao_multiply(nt, rgba, ao_distance=0.25, ao_strength=0.24, target_input=bsdf.inputs["Base Color"])

            elif kind == "stone":
                # Real 2K CC0 stone PBR cropped/scaled as a monolithic architectural slab (no tile seams!)
                mp = nt.nodes.new("ShaderNodeMapping")
                mp.inputs["Location"].default_value = (0.14, 0.16, 0.0)
                mp.inputs["Scale"].default_value = (0.28, 0.28, 0.28)
                nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
                if "pbr_stone_albedo_2k" in shared_pbr:
                    s_img = bpy.data.images.load(shared_pbr["pbr_stone_albedo_2k"], check_existing=True)
                    s_tex = nt.nodes.new("ShaderNodeTexImage")
                    s_tex.image = s_img
                    nt.links.new(mp.outputs["Vector"], s_tex.inputs["Vector"])
                    # Blend 26% subtle marble mineral veining with 74% clean light stone base
                    mix_st = nt.nodes.new("ShaderNodeMix")
                    mix_st.data_type = "RGBA"
                    mix_st.inputs["Factor"].default_value = 0.26
                    mix_st.inputs["A"].default_value = rgba
                    nt.links.new(s_tex.outputs["Color"], mix_st.inputs["B"])
                    _wire_ao_multiply(nt, mix_st.outputs["Result"], ao_distance=0.25, ao_strength=0.18, target_input=bsdf.inputs["Base Color"])
                else:
                    _wire_ao_multiply(nt, rgba, ao_distance=0.25, ao_strength=0.18, target_input=bsdf.inputs["Base Color"])
                if "pbr_stone_normal_2k" in shared_pbr:
                    _wire_normal_map(nt, shared_pbr["pbr_stone_normal_2k"], mp.outputs["Vector"], 0.06, bsdf.inputs["Normal"])
                if "pbr_stone_roughness_2k" in shared_pbr:
                    _wire_roughness_map(nt, shared_pbr["pbr_stone_roughness_2k"], mp.outputs["Vector"], 0.16, 0.30, bsdf.inputs["Roughness"])
                if "Coat Weight" in bsdf.inputs:
                    bsdf.inputs["Coat Weight"].default_value = 0.26
                    bsdf.inputs["Coat Roughness"].default_value = 0.12

            elif kind in ("wallpaper", "paint", "plaster"):
                mp = nt.nodes.new("ShaderNodeMapping")
                mp.inputs["Scale"].default_value = (1.6, 1.6, 1.6)
                nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
                if "pbr_plaster_normal_2k" in shared_pbr and mid != "door_white_enamel":
                    _wire_normal_map(nt, shared_pbr["pbr_plaster_normal_2k"], mp.outputs["Vector"], 0.12 if kind == "wallpaper" else 0.06, bsdf.inputs["Normal"])
                if "pbr_plaster_roughness_2k" in shared_pbr and mid != "door_white_enamel":
                    _wire_roughness_map(nt, shared_pbr["pbr_plaster_roughness_2k"], mp.outputs["Vector"], max(0.65, rough - 0.10), min(0.95, rough + 0.08), bsdf.inputs["Roughness"])
                _wire_ao_multiply(nt, rgba, ao_distance=0.45, ao_strength=0.26, target_input=bsdf.inputs["Base Color"])

            else:
                _wire_ao_multiply(nt, rgba, ao_distance=0.30, ao_strength=0.22, target_input=bsdf.inputs["Base Color"])
                if kind == "matte_laminate" and "Coat Weight" in bsdf.inputs and rough < 0.25:
                    bsdf.inputs["Coat Weight"].default_value = 0.58
                    bsdf.inputs["Coat Roughness"].default_value = 0.06

        mats[mid] = mat

    return mats


# ------------------------- Floor, Ceiling, Walls & Openings -------------------------

def build_polygon_slab(name: str, poly_mm: list, origin_mm: list, direction_deg: float, uv_tile_m: tuple[float, float], z_m: float, mat, col, flip: bool = False):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    verts = [bm.verts.new((p[0] / 1000.0, p[1] / 1000.0, z_m)) for p in poly_mm]
    if flip:
        verts.reverse()
    face = bm.faces.new(verts)
    bmesh.ops.triangulate(bm, faces=[face])

    ox, oy = origin_mm[0] / 1000.0, origin_mm[1] / 1000.0
    ang = math.radians(direction_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    tu, tv = max(uv_tile_m[0], 1e-4), max(uv_tile_m[1], 1e-4)

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for loop in f.loops:
            px, py = loop.vert.co.x, loop.vert.co.y
            rx = (px - ox) * ca + (py - oy) * sa
            ry = -(px - ox) * sa + (py - oy) * ca
            loop[uv_layer].uv = (rx / tu, ry / tv)

    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    assign_mat(obj, mat)
    link_obj(obj, col)
    return obj


def build_walls_and_openings(room: dict, mats: dict, col, mat_tiles: dict | None = None) -> list[dict]:
    """Build architecture and return window portal specs for Cycles portal lighting."""
    geom = room["geometry"]
    mat_tiles = mat_tiles or {}
    ops_by_wall: dict[str, list] = {}
    for op in geom["openings"]:
        ops_by_wall.setdefault(op["wall_id"], []).append(op)

    window_portals: list[dict] = []

    for w in geom["walls"]:
        x1, y1 = w["start_mm"][0] / 1000.0, w["start_mm"][1] / 1000.0
        x2, y2 = w["end_mm"][0] / 1000.0, w["end_mm"][1] / 1000.0
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 0.01:
            continue
        ux, uy = dx / length, dy / length
        nx, ny = uy, -ux
        yaw = math.atan2(dy, dx)
        thick = w["thickness_mm"] / 1000.0
        height = w["height_mm"] / 1000.0

        mat_w = mats[w["finish_interior"]]
        w_tile = tuple(mat_tiles.get(w["finish_interior"], [1.0, 1.0]))
        bb_mat = mats[w["baseboard_material_id"]] if w.get("baseboard_material_id") else None
        bb_h = w.get("baseboard_height_mm", 60) / 1000.0
        cor_mat = mats[w["cornice_material_id"]] if w.get("cornice_material_id") else None
        cor_h = w.get("cornice_height_mm", 75) / 1000.0
        wall_n = thick * 0.5
        ext_pad = 0.04 if w["kind"] == "exterior" else 0.0

        def place_box(tag: str, mat_obj, s0: float, s1: float, z0: float, z1: float, n_off: float, n_thick: float, bevel: float = 0.0, t_kind: str = "wall", t_id: str | None = None, t_slot: str = "finish_interior", t_mat_id: str = "", uv_tile: tuple[float, float] = (1.0, 1.0)):
            if s1 - s0 <= 1e-4 or z1 - z0 <= 1e-4:
                return None
            sm = 0.5 * (s0 + s1)
            zm = 0.5 * (z0 + z1)
            cx = x1 + ux * sm + nx * n_off
            cy = y1 + uy * sm + ny * n_off
            obj = make_box(f"{w['id']}_{tag}", (cx, cy, zm), (s1 - s0, n_thick, z1 - z0), mat_obj, col, rot_euler=(0.0, 0.0, yaw), bevel_w=bevel, bevel_seg=2, uv_tile=uv_tile)
            tag_mesh(obj, t_kind, t_id or w["id"], t_slot, t_mat_id or getattr(mat_obj, "name", ""))
            return obj

        w_ops = sorted(ops_by_wall.get(w["id"], []), key=lambda o: o["offset_from_start_mm"])
        cursor = 0.0

        for op in w_ops:
            o0 = max(0.0, op["offset_from_start_mm"] / 1000.0)
            o1 = min(length, o0 + op["width_mm"] / 1000.0)
            sill = op["sill_height_mm"] / 1000.0
            oh = op["height_mm"] / 1000.0
            top = min(height, sill + oh)

            if o0 > cursor + 1e-3:
                c_start = cursor - (ext_pad if cursor == 0.0 else 0.0)
                place_box(f"pier_{op['id']}", mat_w, c_start, o0, 0.0, height, wall_n, thick, bevel=0.0, uv_tile=w_tile)
                if bb_mat and bb_h > 0:
                    place_box(f"bb_{op['id']}", bb_mat, cursor, o0, 0.0, bb_h, -0.007, 0.015, bevel=0.002, t_slot="baseboard_material_id")

            if sill > 1e-3:
                place_box(f"sillw_{op['id']}", mat_w, o0, o1, 0.0, sill, wall_n, thick, bevel=0.0, uv_tile=w_tile)
                if bb_mat and bb_h > 0:
                    place_box(f"bbs_{op['id']}", bb_mat, o0, o1, 0.0, bb_h, -0.007, 0.015, bevel=0.002, t_slot="baseboard_material_id")

            if top < height - 1e-3:
                place_box(f"head_{op['id']}", mat_w, o0, o1, top, height, wall_n, thick, bevel=0.0, uv_tile=w_tile)

            f_mat = mats.get(op.get("frame_material_id") or "metal_black", mats["metal_black"])
            p_mat = mats.get(op.get("panel_material_id") or "door_white_enamel", mats["door_white_enamel"])

            if op["kind"] == "door":
                cw = 0.068
                place_box(f"casL_{op['id']}", p_mat, o0 - cw, o0 + 0.016, 0.0, top - 0.016, -0.011, 0.022, bevel=0.003, t_kind="opening", t_id=op["id"], t_slot="panel_material_id")
                place_box(f"casR_{op['id']}", p_mat, o1 - 0.016, o1 + cw, 0.0, top - 0.016, -0.011, 0.022, bevel=0.003, t_kind="opening", t_id=op["id"], t_slot="panel_material_id")
                place_box(f"casT_{op['id']}", p_mat, o0 - cw, o1 + cw, top - 0.016, top + cw, -0.011, 0.022, bevel=0.003, t_kind="opening", t_id=op["id"], t_slot="panel_material_id")
                place_box(f"leaf_{op['id']}", p_mat, o0 + 0.018, o1 - 0.018, 0.006, top - 0.018, 0.036, 0.044, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="panel_material_id")
                if (op.get("panel_material_id") or "door_white_enamel") == "door_white_enamel":
                    place_box(f"stripe_{op['id']}", f_mat, o0 + 0.016, o1 - 0.016, 0.96, 0.976, 0.012, 0.008, bevel=0.001, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"revL_{op['id']}", f_mat, o0 + 0.015, o0 + 0.021, 0.008, top - 0.016, 0.014, 0.008, bevel=0.001, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"revR_{op['id']}", f_mat, o1 - 0.021, o1 - 0.015, 0.008, top - 0.016, 0.014, 0.008, bevel=0.001, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                hx = o0 + 0.095 if "left" in op.get("swing_dir", "inward_left") else o1 - 0.095
                place_box(f"hrose_{op['id']}", f_mat, hx - 0.022, hx + 0.022, 0.946, 0.990, -0.008, 0.022, bevel=0.005, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"hneck_{op['id']}", f_mat, hx - 0.009, hx + 0.009, 0.959, 0.977, -0.028, 0.035, bevel=0.003, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"hlev_{op['id']}", f_mat, hx - 0.008, hx + 0.115, 0.960, 0.976, -0.048, 0.016, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")

            elif op["kind"] == "window":
                has_residential_panel = op.get("panel_material_id") is not None
                win_frame_mat = p_mat if has_residential_panel else f_mat
                sill_mat = p_mat if has_residential_panel else mats.get("door_white_enamel", f_mat)
                place_box(f"wsill_{op['id']}", sill_mat, o0 - 0.045, o1 + 0.045, sill - 0.018, sill + 0.026, wall_n - 0.045, thick + 0.09, bevel=0.006, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                fw = 0.068
                f_n = thick * 0.72
                place_box(f"wfL_{op['id']}", win_frame_mat, o0, o0 + fw, sill + 0.026, top, f_n, 0.072, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"wfR_{op['id']}", win_frame_mat, o1 - fw, o1, sill + 0.026, top, f_n, 0.072, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"wfB_{op['id']}", win_frame_mat, o0, o1, sill + 0.026, sill + 0.026 + fw, f_n, 0.072, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"wfT_{op['id']}", win_frame_mat, o0, o1, top - fw, top, f_n, 0.072, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                w_span = o1 - o0
                if w_span >= 1.6:
                    mull_fracs = (1.0 / 3.0, 2.0 / 3.0)
                else:
                    mull_fracs = (0.5,)
                for idx_m, frac in enumerate(mull_fracs):
                    ms = o0 + w_span * frac
                    place_box(f"wmull_{op['id']}_{idx_m}", win_frame_mat, ms - 0.028, ms + 0.028, sill + 0.026, top, f_n, 0.068, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                if not has_residential_panel and (top - sill) >= 1.8:
                    # Historic upper transom horizontal mullion
                    trans_z = sill + (top - sill) * 0.68
                    place_box(f"wtrans_{op['id']}", win_frame_mat, o0 + fw, o1 - fw, trans_z - 0.026, trans_z + 0.026, f_n, 0.066, bevel=0.004, t_kind="opening", t_id=op["id"], t_slot="frame_material_id")
                place_box(f"wglass_{op['id']}", mats["glass_arch"], o0 + fw, o1 - fw, sill + 0.026 + fw, top - fw, f_n, 0.010, bevel=0.0, t_kind="opening", t_id=op["id"], t_slot="glass")
                if has_residential_panel:
                    rad_w = min(1.55, w_span * 0.72)
                    rc = 0.5 * (o0 + o1)
                    place_box(f"rad_{op['id']}", p_mat, rc - rad_w * 0.5, rc + rad_w * 0.5, 0.16, min(sill - 0.12, 0.60), -0.065, 0.09, bevel=0.008, t_kind="opening", t_id=op["id"], t_slot="radiator")
                    place_box(f"ctrack_{op['id']}", f_mat, o0 - 0.24, o1 + 0.24, height - 0.088, height - 0.074, -0.11, 0.018, bevel=0.002, t_kind="opening", t_id=op["id"], t_slot="curtains")
                    c_mat = mats["fabric_curtain_linen"]
                    u_v = Vector((ux, uy, 0.0))
                    n_v = Vector((nx, ny, 0.0))
                    for side_idx, (cs, cw_len) in enumerate(((o0 - 0.22, 0.44), (o1 - 0.22, 0.44))):
                        orig = Vector((x1 + ux * cs - nx * 0.11, y1 + uy * cs - ny * 0.11, 0.012))
                        co = make_draped_curtain(f"curtain_{op['id']}_{side_idx}", orig, u_v, n_v, cw_len, height - 0.092, c_mat, col, folds=6, depth=0.065)
                        tag_mesh(co, "opening", op["id"], "curtains", "fabric_curtain_linen")

                # Record exact window center & inward direction for Cycles Window Portal!
                sm = 0.5 * (o0 + o1)
                zm = 0.5 * (sill + top)
                window_portals.append({
                    "id": op["id"],
                    "pos": Vector((x1 + ux * sm + nx * (thick + 0.04), y1 + uy * sm + ny * (thick + 0.04), zm)),
                    "inward": Vector((-nx, -ny, 0.0)),
                    "width": w_span,
                    "height": top - sill,
                })

            elif op["kind"] == "arch":
                r_arch = (o1 - o0) * 0.5
                spring_z = top - r_arch
                steps = 12
                for k in range(steps):
                    a0 = math.pi * (k / steps)
                    a1 = math.pi * ((k + 1) / steps)
                    am = 0.5 * (a0 + a1)
                    sx0 = o0 + r_arch - r_arch * math.cos(a0)
                    sx1 = o0 + r_arch - r_arch * math.cos(a1)
                    arch_z = spring_z + r_arch * math.sin(am)
                    if arch_z < top - 0.005:
                        place_box(f"arch_{op['id']}_{k}", mat_w, min(sx0, sx1), max(sx0, sx1), arch_z, top, wall_n, thick, bevel=0.0)
                c_mat = mats.get(op.get("panel_material_id") or "fabric_curtain_linen", mats["fabric_curtain_linen"])
                u_v = Vector((ux, uy, 0.0))
                n_v = Vector((nx, ny, 0.0))
                for side_idx, (cs, cw_len) in enumerate(((o0 + 0.01, 0.20), (o1 - 0.21, 0.20))):
                    orig = Vector((x1 + ux * cs + nx * wall_n, y1 + uy * cs + ny * wall_n, 0.01))
                    ao = make_draped_curtain(f"acurt_{op['id']}_{side_idx}", orig, u_v, n_v, cw_len, spring_z + r_arch * 0.72, c_mat, col, folds=4, depth=0.045)
                    tag_mesh(ao, "opening", op["id"], "panel_material_id", op.get("panel_material_id") or "fabric_curtain_linen")

            cursor = o1

        if cursor < length - 1e-3:
            c_start = cursor - (ext_pad if cursor == 0.0 else 0.0)
            place_box("pier_end", mat_w, c_start, length + ext_pad, 0.0, height, wall_n, thick, bevel=0.0, uv_tile=w_tile)
            if bb_mat and bb_h > 0:
                place_box("bb_end", bb_mat, cursor, length, 0.0, bb_h, -0.007, 0.015, bevel=0.002, t_slot="baseboard_material_id")

        if cor_mat and cor_h > 0:
            place_box("cor_main", cor_mat, 0.0, length, height - cor_h, height, -0.020, 0.040, bevel=0.003, t_slot="cornice_material_id")
            place_box("cor_lip", cor_mat, 0.0, length, height - cor_h * 0.42, height, -0.038, 0.028, bevel=0.003)

    return window_portals


# ------------------------- Sculpted ArchViz Furniture -------------------------

def build_furniture(room: dict, mats: dict, col, model_files: dict[str, str]) -> None:
    for obj_spec in room["objects"]:
        oid = obj_spec["id"]
        preset = obj_spec["shape_preset"]
        cx, cy, cz = [v / 1000.0 for v in obj_spec["position_mm"]]
        w = obj_spec["dimensions_mm"]["width"] / 1000.0
        d = obj_spec["dimensions_mm"]["depth"] / 1000.0
        h = obj_spec["dimensions_mm"]["height"] / 1000.0
        yaw_rad = math.radians(float(obj_spec["rotation_deg"][2]))
        ca, sa = math.cos(yaw_rad), math.sin(yaw_rad)
        slots = obj_spec["materials"]

        def resolve_slot(slot: str, fb: str | None = None) -> tuple[str, str]:
            if slot in slots:
                return slot, slots[slot]
            if fb and fb in slots:
                return fb, slots[fb]
            first_k = next(iter(slots.keys()))
            return first_k, slots[first_k]

        def m_for(slot: str, fb: str | None = None):
            _, mid = resolve_slot(slot, fb)
            return mats[mid]

        def to_world(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (cx + lx * ca - ly * sa, cy + lx * sa + ly * ca, cz + lz)

        def lbox(tag: str, slot: str, lx: float, ly: float, lz_bot: float, sx: float, sy: float, sz: float, bevel: float = 0.005, subsurf: int = 0, extra_rot: tuple[float, float, float] = (0, 0, 0), fb: str | None = None):
            pos = to_world(lx, ly, lz_bot + sz * 0.5)
            rot = (extra_rot[0], extra_rot[1], yaw_rad + extra_rot[2])
            r_slot, r_mid = resolve_slot(slot, fb)
            o = make_box(f"{oid}_{tag}", pos, (sx, sy, sz), mats[r_mid], col, rot_euler=rot, bevel_w=bevel, bevel_seg=3, subsurf=subsurf)
            tag_mesh(o, "object", oid, r_slot, r_mid)
            return o

        def lcush(tag: str, slot: str, lx: float, ly: float, lz_bot: float, sx: float, sy: float, sz: float, extra_rot: tuple[float, float, float] = (0, 0, 0), puff: float = 0.065, wrinkle: float = 0.0045, fb: str | None = None):
            pos = to_world(lx, ly, lz_bot + sz * 0.5)
            rot = (extra_rot[0], extra_rot[1], yaw_rad + extra_rot[2])
            r_slot, r_mid = resolve_slot(slot, fb)
            o = make_soft_cushion(f"{oid}_{tag}", pos, (sx, sy, sz), mats[r_mid], col, rot_euler=rot, puff=puff, wrinkle=wrinkle)
            tag_mesh(o, "object", oid, r_slot, r_mid)
            return o

        def lcyl(tag: str, slot: str, lx: float, ly: float, lz_bot: float, rb: float, rt: float, ch: float, segs: int = 24, extra_rot: tuple[float, float, float] = (0, 0, 0), fb: str | None = None):
            pos = to_world(lx, ly, lz_bot)
            rot = (extra_rot[0], extra_rot[1], yaw_rad + extra_rot[2])
            r_slot, r_mid = resolve_slot(slot, fb)
            o = make_cylinder(f"{oid}_{tag}", pos, rb, rt, ch, mats[r_mid], col, segments=segs, rot_euler=rot)
            tag_mesh(o, "object", oid, r_slot, r_mid)
            return o

        # Native .glb / .gltf / .obj / .blend asset import with clean unparenting, auto-fit & smart material preservation!
        obj_params = obj_spec.get("params") or {}
        m_asset = obj_params.get("model_asset_id")
        if m_asset and m_asset in model_files and Path(model_files[m_asset]).exists():
            mpath = Path(model_files[m_asset])
            before = set(bpy.data.objects)
            suf = mpath.suffix.lower()
            if suf in (".glb", ".gltf"):
                bpy.ops.import_scene.gltf(filepath=str(mpath))
            elif suf == ".obj":
                bpy.ops.wm.obj_import(filepath=str(mpath))
            elif suf == ".blend":
                with bpy.data.libraries.load(str(mpath), link=False) as (data_from, data_to):
                    data_to.objects = list(data_from.objects)
                for bo in data_to.objects:
                    if bo is not None and bo.type == "MESH":
                        link_obj(bo, col)

            new_objs = [o for o in bpy.data.objects if o not in before]
            imported = [o for o in new_objs if o.type == "MESH" and len(o.data.polygons) > 0]
            bpy.context.view_layer.update()

            # Bake world transforms cleanly before unparenting so nested glTF hierarchies NEVER scatter!
            for mo in imported:
                mw = mo.matrix_world.copy()
                mo.parent = None
                mo.matrix_world = mw
                if mo.name not in col.objects:
                    try:
                        col.objects.link(mo)
                    except RuntimeError:
                        pass
            for extra in new_objs:
                if extra not in imported:
                    bpy.data.objects.remove(extra, do_unlink=True)

            # Optional split_half ("left" / "right") for paired models like two-panel studio curtains!
            split_half = obj_params.get("split_half")
            if split_half in ("left", "right") and len(imported) >= 2:
                # Group by median X coordinate in imported world space
                centers_x = []
                for mo in imported:
                    xs = [(mo.matrix_world @ Vector(v)).x for v in mo.bound_box]
                    centers_x.append(0.5 * (min(xs) + max(xs)))
                mid_x = 0.5 * (min(centers_x) + max(centers_x))
                kept = []
                for mo, mcx in zip(imported, centers_x):
                    is_left = mcx <= mid_x
                    if (split_half == "left" and is_left) or (split_half == "right" and not is_left):
                        kept.append(mo)
                    else:
                        bpy.data.objects.remove(mo, do_unlink=True)
                if kept:
                    imported = kept

            # Optional pre-fit rotation so model front aligns with canonical -Y front!
            pre_rot_deg = float(obj_params.get("model_rot_z_deg", 0.0))
            if abs(pre_rot_deg) > 1e-3 and imported:
                from mathutils import Matrix
                rot_m = Matrix.Rotation(math.radians(pre_rot_deg), 4, "Z")
                for mo in imported:
                    mo.matrix_world = rot_m @ mo.matrix_world

            if imported:
                mins = Vector((1e9, 1e9, 1e9))
                maxs = Vector((-1e9, -1e9, -1e9))
                for mo in imported:
                    for v in mo.bound_box:
                        wv = mo.matrix_world @ Vector(v)
                        mins = Vector((min(mins.x, wv.x), min(mins.y, wv.y), min(mins.z, wv.z)))
                        maxs = Vector((max(maxs.x, wv.x), max(maxs.y, wv.y), max(maxs.z, wv.z)))
                ext = maxs - mins
                fit_mode = obj_params.get("fit_mode", "uniform")
                if fit_mode == "stretch":
                    sx = w / max(ext.x, 1e-4)
                    sy = d / max(ext.y, 1e-4)
                    sz = h / max(ext.z, 1e-4)
                else:
                    # Uniform scale preserving exact natural proportions (fit inside target box!)
                    u_scale = min(w / max(ext.x, 1e-4), d / max(ext.y, 1e-4), h / max(ext.z, 1e-4))
                    if obj_params.get("fit_height", False):
                        u_scale = h / max(ext.z, 1e-4)
                    sx = sy = sz = u_scale

                parent = bpy.data.objects.new(oid, None)
                link_obj(parent, col)
                center_bot = Vector(((mins.x + maxs.x) * 0.5, (mins.y + maxs.y) * 0.5, mins.z))

                keep_native = obj_params.get("keep_native_materials", True)
                override_all_slot = obj_params.get("override_slot")  # e.g. "curtain" to re-skin whole curtain mesh
                override_keywords = obj_params.get("override_keywords") or {}  # e.g. {"leather": "upholstery"}

                for mo in imported:
                    mo.location -= center_bot
                    mo.parent = parent
                    shade_smooth(mo)
                    if _GLB_MODE and len(mo.data.polygons) > 7500:
                        dec = mo.modifiers.new(name="GlbDecimate", type="DECIMATE")
                        dec.ratio = max(0.12, min(0.85, 6500.0 / float(len(mo.data.polygons))))

                    lname = mo.name.lower()
                    mnames = " ".join((m.name.lower() for m in mo.data.materials if m)) if mo.data.materials else ""
                    combined_name = lname + " " + mnames

                    if any(k in combined_name for k in ("leg", "wood", "foot", "base", "wheel", "metal", "frame")):
                        rs, rm = resolve_slot("legs", "frame")
                    elif any(k in combined_name for k in ("pillow", "cushion_small")):
                        rs, rm = resolve_slot("pillows", "upholstery")
                    else:
                        rs, rm = resolve_slot(override_all_slot or "upholstery")

                    if override_all_slot:
                        r_s, r_m = resolve_slot(override_all_slot)
                        assign_mat(mo, mats[r_m])
                        rs, rm = r_s, r_m
                    elif override_keywords:
                        matched_slot = None
                        for kw, target_slot in override_keywords.items():
                            if kw.lower() in combined_name:
                                matched_slot = target_slot
                                break
                        if matched_slot:
                            r_s, r_m = resolve_slot(matched_slot)
                            assign_mat(mo, mats[r_m])
                            rs, rm = r_s, r_m
                        elif not keep_native or not mo.data.materials:
                            assign_mat(mo, mats[rm])
                    elif not keep_native or not mo.data.materials:
                        assign_mat(mo, mats[rm])

                    tag_mesh(mo, "object", oid, rs, rm)

                parent.scale = (sx, sy, sz)
                parent.location = (cx, cy, cz)
                parent.rotation_euler = (0.0, 0.0, yaw_rad)
                continue

        if preset == "sofa_modern":
            leg_h = 0.145
            base_h = 0.105
            seat_h = 0.185
            arm_w = 0.12
            back_t = 0.155
            inner_w = max(0.5, w - 2.0 * arm_w)

            # 4 delicately splayed tapered Scandinavian wooden legs (exact endpoint-to-endpoint!)
            r_leg_s, r_leg_m = resolve_slot("legs", "frame")
            for i_l, (sx_s, sy_s) in enumerate(((-1, -1), (1, -1), (-1, 1), (1, 1))):
                p_bot = to_world(sx_s * (w * 0.5 - 0.095), sy_s * (d * 0.5 - 0.095), 0.0)
                p_top = to_world(sx_s * (w * 0.5 - 0.115), sy_s * (d * 0.5 - 0.115), leg_h + 0.015)
                lo = make_cylinder_between(f"{oid}_leg_{i_l}", p_bot, p_top, 0.015, 0.025, mats[r_leg_m], col, segments=22)
                tag_mesh(lo, "object", oid, r_leg_s, r_leg_m)

            # Recessed upholstered/frame plinth deck
            lbox("base", "frame", 0.0, 0.0, leg_h, w - 0.025, d - 0.025, base_h, bevel=0.018, fb="upholstery")

            # Two sculpted, organically plump seat cushions
            cw = (inner_w - 0.016) * 0.5
            for idx_c, side in enumerate((-1, 1)):
                lcush(f"seat_{idx_c}", "upholstery", side * (cw * 0.5 + 0.008), -0.055, leg_h + base_h - 0.005, cw, d - back_t - 0.01, seat_h, puff=0.075, wrinkle=0.005)

            # Rear back shell
            lbox("backshell", "upholstery", 0.0, d * 0.5 - back_t * 0.40, leg_h + base_h, w - 0.03, back_t * 0.70, h - leg_h - base_h - 0.10, bevel=0.024)

            # Two plush slightly tilted ergonomic backrest cushions
            back_h = h - leg_h - base_h - seat_h + 0.07
            for idx_b, side in enumerate((-1, 1)):
                lcush(
                    f"back_{idx_b}", "upholstery",
                    side * (cw * 0.5 + 0.008), d * 0.5 - back_t - 0.05, leg_h + base_h + seat_h - 0.03,
                    cw - 0.016, 0.195, back_h,
                    extra_rot=(math.radians(-9.0), 0.0, 0.0), puff=0.095, wrinkle=0.006,
                )

            # Soft rounded modern armrests
            for idx_a, side in enumerate((-1, 1)):
                lcush(f"arm_{idx_a}", "upholstery", side * (w * 0.5 - arm_w * 0.5), -0.015, leg_h + base_h - 0.005, arm_w, d - 0.03, 0.355, puff=0.045, wrinkle=0.003)

            # Real pinched-corner plush square throw pillows leaning naturally BACK into sofa corners!
            r_pil_s, r_pil_m = resolve_slot("pillows", "upholstery")
            for idx_p, side in enumerate((-1, 1)):
                p_pos = to_world(side * (inner_w * 0.5 - 0.21), 0.05, leg_h + base_h + seat_h + 0.165)
                q_yaw = Euler((0.0, 0.0, yaw_rad + side * math.radians(-38.0))).to_quaternion()
                q_lean = Euler((math.radians(-16.0), 0.0, 0.0)).to_quaternion()
                p_rot = tuple((q_yaw @ q_lean).to_euler())
                po = make_throw_pillow(f"{oid}_pillow_{idx_p}", p_pos, 0.40, 0.38, 0.145, mats[r_pil_m], col, rot_euler=p_rot)
                tag_mesh(po, "object", oid, r_pil_s, r_pil_m)

        elif preset in ("chair_bar_modern", "chair_dining"):
            seat_z = h * 0.65 if preset == "chair_bar_modern" else 0.45
            # Splayed tapered Scandinavian oak legs (exact endpoint-to-endpoint so feet flare cleanly outward!)
            r_leg_s, r_leg_m = resolve_slot("legs", "frame")
            for i_l, (sx_s, sy_s) in enumerate(((-1, -1), (1, -1), (-1, 1), (1, 1))):
                p_bot = to_world(sx_s * (w * 0.43), sy_s * (d * 0.43), 0.0)
                p_top = to_world(sx_s * (w * 0.35), sy_s * (d * 0.35), seat_z + 0.005)
                lo = make_cylinder_between(f"{oid}_leg_{i_l}", p_bot, p_top, 0.013, 0.020, mats[r_leg_m], col, segments=20)
                tag_mesh(lo, "object", oid, r_leg_s, r_leg_m)
            bar_z = seat_z * 0.33
            # Footrest bars match the exact tapered leg span at height bar_z!
            frac_b = bar_z / max(seat_z, 0.01)
            bx = w * (0.43 * (1.0 - frac_b) + 0.35 * frac_b)
            by = d * (0.43 * (1.0 - frac_b) + 0.35 * frac_b)
            lbox("barF", "frame", 0.0, -by, bar_z, bx * 2.0, 0.016, 0.016, bevel=0.004, fb="legs")
            lbox("barB", "frame", 0.0, by, bar_z, bx * 2.0, 0.016, 0.016, bevel=0.004, fb="legs")
            lbox("barL", "frame", -bx, 0.0, bar_z, 0.016, by * 2.0, 0.016, bevel=0.004, fb="legs")
            lbox("barR", "frame", bx, 0.0, bar_z, 0.016, by * 2.0, 0.016, bevel=0.004, fb="legs")
            lcush("seat", "upholstery", 0.0, 0.0, seat_z - 0.01, w * 0.90, d * 0.88, 0.068, puff=0.075, wrinkle=0.003)
            lcush("back", "upholstery", 0.0, d * 0.36, seat_z + 0.04, w * 0.88, 0.072, h - seat_z - 0.04, extra_rot=(math.radians(-7.5), 0.0, 0.0), puff=0.08, wrinkle=0.003)
            for idx_w, side in enumerate((-1, 1)):
                lcush(f"wing_{idx_w}", "upholstery", side * (w * 0.41), d * 0.14, seat_z + 0.04, 0.060, d * 0.46, (h - seat_z - 0.05) * 0.56, puff=0.06, wrinkle=0.002)

        elif preset == "chair_desk":
            seat_z = 0.45
            lcyl("stem", "legs", 0.0, 0.0, 0.055, 0.024, 0.024, seat_z - 0.055, segs=22, fb="frame")
            for k in range(5):
                a = math.radians(k * 72)
                lbox(f"foot_{k}", "legs", math.cos(a) * 0.15, math.sin(a) * 0.15, 0.045, 0.28, 0.032, 0.026, bevel=0.006, extra_rot=(0, 0, a), fb="frame")
                lcyl(f"wheel_{k}", "legs", math.cos(a) * 0.26, math.sin(a) * 0.26, 0.0, 0.022, 0.022, 0.045, segs=14, fb="frame")
            lcush("seat", "upholstery", 0.0, 0.0, seat_z, w * 0.86, d * 0.82, 0.085, puff=0.08, wrinkle=0.0035)
            lcush("back", "upholstery", 0.0, d * 0.34, seat_z + 0.07, w * 0.82, 0.075, h - seat_z - 0.07, extra_rot=(math.radians(-6.5), 0.0, 0.0), puff=0.085, wrinkle=0.0035)
            for idx_a, side in enumerate((-1, 1)):
                lbox(f"arm_{idx_a}", "frame", side * (w * 0.43), 0.0, seat_z + 0.05, 0.036, d * 0.58, 0.19, bevel=0.008, fb="legs")

        elif preset == "desk_modern":
            top_t = 0.036
            lbox("top", "top", 0.0, 0.0, h - top_t, w, d, top_t, bevel=0.006)
            for idx_s, side in enumerate((-1, 1)):
                lx = side * (w * 0.5 - 0.048)
                lbox(f"legF_{idx_s}", "legs", lx, -d * 0.5 + 0.048, 0.0, 0.030, 0.030, h - top_t, bevel=0.004, fb="frame")
                lbox(f"legB_{idx_s}", "legs", lx, d * 0.5 - 0.048, 0.0, 0.030, 0.030, h - top_t, bevel=0.004, fb="frame")
                lbox(f"sled_{idx_s}", "legs", lx, 0.0, 0.014, 0.030, d - 0.08, 0.024, bevel=0.004, fb="frame")
            lbox("apron", "frame", 0.0, 0.0, h - top_t - 0.085, w - 0.12, d - 0.12, 0.075, bevel=0.004, fb="top")

        elif preset == "tv_console":
            leg_h = 0.185
            body_h = h - leg_h
            for i_l, (lx, ly) in enumerate((
                (-w * 0.42, -d * 0.35), (w * 0.42, -d * 0.35),
                (-w * 0.42, d * 0.35), (w * 0.42, d * 0.35),
            )):
                lcyl(f"leg_{i_l}", "legs", lx, ly, 0.0, 0.016, 0.027, leg_h, segs=20, fb="front")
            lbox("rail", "legs", 0.0, 0.0, leg_h - 0.038, w - 0.08, d - 0.06, 0.038, bevel=0.005, fb="front")
            lbox("top", "top", 0.0, 0.0, h - 0.024, w, d, 0.024, bevel=0.005, fb="front")
            lbox("body", "front", 0.0, 0.01, leg_h, w - 0.012, d - 0.022, body_h - 0.024, bevel=0.004)
            door_w = (w - 0.04) / 4.0
            for idx_d in range(3):
                dx_c = -w * 0.5 + 0.02 + door_w * (idx_d + 0.5)
                lbox(f"door_{idx_d}", "front", dx_c, -d * 0.5 + 0.01, leg_h + 0.01, door_w - 0.007, 0.020, body_h - 0.044, bevel=0.003)
            for idx_h, hx in enumerate((-w * 0.035, w * 0.035, w * 0.27)):
                lbox(f"pull_{idx_h}", "hardware", hx, -d * 0.5 - 0.012, leg_h + body_h * 0.48, 0.014, 0.020, 0.056, bevel=0.003, fb="legs")
            slat_x0 = w * 0.25
            for s_i in range(10):
                sx_c = slat_x0 + 0.016 + s_i * ((door_w - 0.022) / 10.0)
                lcyl(f"flute_{s_i}", "front", sx_c, -d * 0.5 - 0.002, leg_h + 0.01, 0.011, 0.011, body_h - 0.044, segs=12)

        elif preset == "tv_screen":
            lbox("bezel", "frame", 0.0, 0.0, 0.0, w, d, h, bevel=0.005)
            lbox("panel", "screen", 0.0, -d * 0.5 - 0.003, 0.016, w - 0.028, 0.006, h - 0.032, bevel=0.001, fb="frame")

        elif preset == "kitchen_peninsula":
            top_t = 0.040
            lbox("top", "countertop", 0.0, 0.0, h - top_t, w, d, top_t, bevel=0.006)
            lt = 0.034
            lbox("legFR", "frame", w * 0.5 - 0.034, -d * 0.5 + 0.034, 0.0, lt, lt, h - top_t, bevel=0.004)
            lbox("legBR", "frame", w * 0.5 - 0.034, d * 0.5 - 0.034, 0.0, lt, lt, h - top_t, bevel=0.004)
            lbox("legTopR", "frame", w * 0.5 - 0.034, 0.0, h - top_t - 0.034, lt, d - 0.04, lt, bevel=0.004)
            lbox("legFL", "frame", -w * 0.5 + 0.034, -d * 0.5 + 0.034, 0.0, lt, lt, h - top_t, bevel=0.004)
            lbox("cab", "front", -w * 0.06, d * 0.16, 0.10, w * 0.84, d * 0.55, h - top_t - 0.10, bevel=0.004)
            lbox("plinth", "frame", -w * 0.06, d * 0.18, 0.0, w * 0.80, d * 0.48, 0.10, bevel=0.002)

        elif preset == "kitchen_cooktop_run":
            counter_h = 0.88
            top_t = 0.040
            plinth_h = 0.10
            lbox("plinth", "frame", 0.0, 0.04, 0.0, w - 0.02, d - 0.08, plinth_h, bevel=0.002, fb="front")
            lbox("base", "front", 0.0, 0.0, plinth_h, w, d - 0.02, counter_h - top_t - plinth_h, bevel=0.004)
            lbox("top", "countertop", 0.0, 0.0, counter_h - top_t, w, d, top_t, bevel=0.006)
            lbox("oven", "appliances", 0.0, -d * 0.5 - 0.008, plinth_h + 0.14, min(0.59, w * 0.58), 0.022, 0.59, bevel=0.004, fb="hardware")
            lbox("oven_hdl", "hardware", 0.0, -d * 0.5 - 0.030, plinth_h + 0.63, min(0.48, w * 0.46), 0.018, 0.020, bevel=0.004)
            lbox("hob", "appliances", 0.0, -0.02, counter_h, min(0.58, w * 0.56), 0.50, 0.010, bevel=0.003, fb="hardware")
            lbox("backsplash", "backsplash", 0.0, d * 0.5 - 0.015, counter_h, w, 0.024, 0.65, bevel=0.002, fb="countertop")
            lcyl("hood", "appliances", 0.0, 0.06, counter_h + 0.66, 0.19, 0.19, max(0.55, h - counter_h - 0.66), segs=40, fb="hardware")

        elif preset == "kitchen_sink_run":
            counter_h = 0.88
            top_t = 0.040
            plinth_h = 0.10
            lbox("plinth", "frame", 0.0, 0.04, 0.0, w - 0.02, d - 0.08, plinth_h, bevel=0.002, fb="front")
            n_doors = max(2, int(round(w / 0.48)))
            dw = (w - 0.02) / n_doors
            for i in range(n_doors):
                dx_c = -w * 0.5 + 0.01 + dw * (i + 0.5)
                lbox(f"cab_{i}", "front", dx_c, 0.0, plinth_h, dw - 0.007, d - 0.02, counter_h - top_t - plinth_h, bevel=0.004)
                lbox(f"hdl_{i}", "hardware", dx_c, -d * 0.5 - 0.012, counter_h - top_t - 0.075, 0.14, 0.016, 0.014, bevel=0.003)
            lbox("top", "countertop", 0.0, 0.0, counter_h - top_t, w, d, top_t, bevel=0.006)
            lbox("sink", "hardware", -w * 0.15, -0.02, counter_h - 0.006, 0.52, 0.42, 0.016, bevel=0.005)
            # Smooth arched gooseneck kitchen faucet
            lcyl("faucet_v", "hardware", -w * 0.15, 0.19, counter_h, 0.017, 0.013, 0.28, segs=20)
            for idx_a, ang in enumerate((25, 55, 90, 125, 160)):
                ar = math.radians(ang)
                fy = 0.19 - 0.075 * (1.0 - math.cos(ar))
                fz = counter_h + 0.28 + 0.065 * math.sin(ar)
                lcyl(f"farc_{idx_a}", "hardware", -w * 0.15, fy, fz, 0.012, 0.012, 0.045, segs=16, extra_rot=(ar, 0, 0))
            lbox("backsplash", "backsplash", 0.0, d * 0.5 - 0.015, counter_h, w, 0.024, 0.65, bevel=0.002, fb="countertop")
            upper_z = counter_h + 0.65
            upper_h = max(0.70, h - upper_z)
            upper_d = 0.35
            for i in range(n_doors):
                dx_c = -w * 0.5 + 0.01 + dw * (i + 0.5)
                u_slot = "upper_oak" if (i == 0 and "upper_oak" in slots) else "upper_front"
                lbox(f"up_{i}", u_slot, dx_c, d * 0.5 - upper_d * 0.5, upper_z, dw - 0.007, upper_d, upper_h, bevel=0.004, fb="front")
            led_pos = to_world(0.0, d * 0.5 - 0.14, upper_z - 0.006)
            lo_led = make_box(f"{oid}_led", led_pos, (w - 0.08, 0.022, 0.008), mats["warm_led_strip"], col, rot_euler=(0, 0, yaw_rad), bevel_w=0.0)
            tag_mesh(lo_led, "object", oid, "upper_front", "warm_led_strip")

        elif preset == "fridge_tall":
            plinth_h = 0.08
            lbox("plinth", "frame", 0.0, 0.03, 0.0, w - 0.02, d - 0.06, plinth_h, bevel=0.002, fb="front")
            lbox("freezer", "front", 0.0, 0.0, plinth_h, w - 0.01, d - 0.01, 0.72, bevel=0.005)
            lbox("fridge", "front", 0.0, 0.0, plinth_h + 0.73, w - 0.01, d - 0.01, h - plinth_h - 0.73, bevel=0.005)
            lbox("hdl_low", "hardware", -w * 0.40, -d * 0.5 - 0.018, plinth_h + 0.42, 0.016, 0.024, 0.26, bevel=0.004)
            lbox("hdl_top", "hardware", -w * 0.40, -d * 0.5 - 0.018, plinth_h + 0.85, 0.016, 0.024, 0.34, bevel=0.004)

        elif preset == "pendant_light":
            lcyl("canopy", "frame", 0.0, 0.0, h - 0.04, 0.055, 0.055, 0.04, segs=24)
            lcyl("cord", "frame", 0.0, 0.0, 0.24, 0.0045, 0.0045, max(0.10, h - 0.28), segs=12)
            lcyl("shade", "shade", 0.0, 0.0, 0.0, w * 0.5, w * 0.14, 0.26, segs=40, fb="frame")
            bulb_pos = to_world(0.0, 0.0, 0.05)
            bo = make_cylinder(f"{oid}_bulb", bulb_pos, 0.032, 0.032, 0.035, mats["warm_led_strip"], col, segments=16)
            tag_mesh(bo, "object", oid, "shade", "warm_led_strip")

        elif preset == "reception_glassblock":
            # Glass-block backlit reception counter with dark wood surround frame + POS monitor (wrap-around blocks like Page 7)!
            ft = 0.044
            top_t = 0.044
            # Dark structural carcass: top, bottom plinth, corner posts, inner administrator desk
            lbox("top", "top", 0.0, 0.0, h - top_t, w, d, top_t, bevel=0.006, fb="frame")
            lbox("plinth", "frame", 0.0, 0.0, 0.0, w, d, 0.055, bevel=0.004)
            for idx_c, (cx_p, cy_p) in enumerate((
                (-w * 0.5 + ft * 0.5, -d * 0.5 + ft * 0.5),
                (w * 0.5 - ft * 0.5, -d * 0.5 + ft * 0.5),
                (-w * 0.5 + ft * 0.5, d * 0.5 - ft * 0.5),
                (w * 0.5 - ft * 0.5, d * 0.5 - ft * 0.5),
            )):
                lbox(f"post_{idx_c}", "frame", cx_p, cy_p, 0.055, ft, ft, h - top_t - 0.055, bevel=0.004)
            # Administrator inner workstation desk shelf at Z=0.74m
            lbox("workdesk", "top", 0.0, 0.06, 0.74, w - 2.0 * ft, d - 0.16, 0.035, bevel=0.004, fb="frame")
            # Warm LED backlight core right behind front & side glass blocks
            lbox("core", "frame", 0.0, -d * 0.5 + 0.14, 0.065, w - 0.24, 0.025, h - top_t - 0.075, bevel=0.002)
            # Individual beveled 3D glass blocks across front (-Y) AND both side cheeks (-X and +X)!
            inner_w = w - 2.0 * ft - 0.015
            inner_d = d - 2.0 * ft - 0.015
            inner_h = h - top_t - 0.075
            ncols = max(5, int(round(inner_w / 0.185)))
            nside = max(2, int(round(inner_d / 0.185)))
            nrows = max(4, int(round(inner_h / 0.185)))
            bw = inner_w / ncols
            bd = inner_d / nside
            bh = inner_h / nrows
            for r_i in range(nrows):
                bz = 0.065 + r_i * bh
                for c_i in range(ncols):
                    bx = -inner_w * 0.5 + (c_i + 0.5) * bw
                    lbox(f"gbF_{r_i}_{c_i}", "glass_blocks", bx, -d * 0.5 + 0.052, bz + 0.005, bw - 0.010, 0.088, bh - 0.010, bevel=0.010, fb="frame")
                for s_i in range(nside):
                    by = -inner_d * 0.5 + (s_i + 0.5) * bd
                    lbox(f"gbR_{r_i}_{s_i}", "glass_blocks", w * 0.5 - 0.052, by, bz + 0.005, 0.088, bd - 0.010, bh - 0.010, bevel=0.010, fb="frame")
                    lbox(f"gbL_{r_i}_{s_i}", "glass_blocks", -w * 0.5 + 0.052, by, bz + 0.005, 0.088, bd - 0.010, bh - 0.010, bevel=0.010, fb="frame")
            # POS touchscreen monitor + payment terminal on countertop (skip when dedicated 3D props sit on counter!)
            if not obj_params.get("no_props"):
                lbox("pos_base", "hardware", 0.10, -0.06, h, 0.16, 0.14, 0.022, bevel=0.004, fb="frame")
                lbox("pos_neck", "hardware", 0.10, -0.04, h + 0.02, 0.045, 0.045, 0.18, bevel=0.003, fb="frame")
                lbox("pos_scr", "hardware", 0.10, -0.06, h + 0.16, 0.34, 0.026, 0.24, bevel=0.005, extra_rot=(math.radians(15), 0, 0), fb="frame")
                lbox("pos_disp", "hardware", -0.24, -0.08, h, 0.04, 0.04, 0.26, bevel=0.003, fb="frame")
                lbox("pos_head", "hardware", -0.24, -0.08, h + 0.25, 0.16, 0.045, 0.08, bevel=0.004, fb="frame")

        elif preset == "lightbox_panel":
            # Tall framed backlit sign panel with exact 1:1 UV on luminous face!
            ft = 0.055
            lbox("frameL", "frame", -w * 0.5 + ft * 0.5, 0.0, 0.0, ft, d, h, bevel=0.005)
            lbox("frameR", "frame", w * 0.5 - ft * 0.5, 0.0, 0.0, ft, d, h, bevel=0.005)
            lbox("frameT", "frame", 0.0, 0.0, h - ft, w, d, ft, bevel=0.005)
            lbox("frameB", "frame", 0.0, 0.0, 0.0, w, d, 0.08, bevel=0.005)
            lbox("back", "frame", 0.0, d * 0.25, 0.08, w - 2.0 * ft, d * 0.45, h - ft - 0.08, bevel=0.002)
            # Illuminated graphic panel mapped 1:1 via uv_tile=(pw, ph)!
            pw = w - 2.0 * ft
            ph = h - ft - 0.08
            r_s, r_m = resolve_slot("lightbox", "frame")
            pos = to_world(0.0, -d * 0.22, 0.08 + ph * 0.5)
            lo = make_box(f"{oid}_face", pos, (pw, 0.024, ph), mats[r_m], col, rot_euler=(0.0, 0.0, yaw_rad), bevel_w=0.0, uv_tile=(pw, ph))
            tag_mesh(lo, "object", oid, r_s, r_m)

        elif preset == "photo_cyclorama":
            # Seamless curved studio paper sweep + wall-mounted multi-color backdrop roll rack!
            cove_r = min(0.55, d * 0.28)
            floor_y0 = -d * 0.5
            wall_y = d * 0.5 - 0.06
            cove_y = wall_y - cove_r
            # Build smooth curved paper sweep mesh along local Y/Z!
            r_bs, r_bm = resolve_slot("backdrop", "frame")
            mesh = bpy.data.meshes.new(f"{oid}_sweep")
            bm = bmesh.new()
            pts_yz: list[tuple[float, float]] = [(floor_y0, 0.006), (cove_y, 0.006)]
            arc_steps = 12
            for k in range(1, arc_steps + 1):
                ang = (math.pi * 0.5) * (k / arc_steps)
                py = cove_y + cove_r * math.sin(ang)
                pz = 0.006 + cove_r * (1.0 - math.cos(ang))
                pts_yz.append((py, pz))
            pts_yz.append((wall_y, h - 0.14))
            rings = []
            for py, pz in pts_yz:
                vL = bm.verts.new(to_world(-w * 0.5, py, pz))
                vR = bm.verts.new(to_world(w * 0.5, py, pz))
                rings.append((vL, vR))
            for idx_r in range(len(rings) - 1):
                bm.faces.new((rings[idx_r][0], rings[idx_r][1], rings[idx_r + 1][1], rings[idx_r + 1][0]))
            bm.to_mesh(mesh)
            bm.free()
            sw_obj = bpy.data.objects.new(f"{oid}_sweep", mesh)
            assign_mat(sw_obj, mats[r_bm])
            link_obj(sw_obj, col)
            sol = sw_obj.modifiers.new(name="Solidify", type="SOLIDIFY")
            sol.thickness = 0.005
            shade_smooth(sw_obj)
            tag_mesh(sw_obj, "object", oid, r_bs, r_bm)

            # Wall brackets + 3 spare colored paper backdrop rolls (white, red, black/grey) like Page 5 & 6!
            for side_i, sx in enumerate((-w * 0.5 - 0.05, w * 0.5 + 0.05)):
                lbox(f"brk_{side_i}", "frame", sx, wall_y - 0.08, h - 0.36, 0.04, 0.24, 0.42, bevel=0.004)
            roll_specs = [
                ("roll_white", "backdrop", 0.0, h - 0.14),
                ("roll_red", "roll_accent", -0.09, h - 0.02),
                ("roll_dark", "frame", -0.18, h - 0.26),
            ]
            for r_tag, r_slot, y_off, z_pos in roll_specs:
                rs, rm = resolve_slot(r_slot, "backdrop")
                p0 = to_world(-w * 0.5 - 0.03, wall_y + y_off, z_pos)
                p1 = to_world(w * 0.5 + 0.03, wall_y + y_off, z_pos)
                ro = make_cylinder_between(f"{oid}_{r_tag}", p0, p1, 0.042, 0.042, mats[rm], col, segments=24)
                tag_mesh(ro, "object", oid, rs, rm)

        elif preset == "studio_light_stand":
            # Wheeled studio C-stand / tripod + Fresnel spotlight or Octabox softbox!
            head_style = (obj_spec.get("params") or {}).get("head_style", "softbox")
            pole_h = h - 0.38
            # 3 splayed tripod legs with caster wheels
            r_fs, r_fm = resolve_slot("frame")
            for k in range(3):
                a = math.radians(k * 120 + 30)
                leg_r = min(w, d) * 0.44
                p_bot = to_world(math.cos(a) * leg_r, math.sin(a) * leg_r, 0.045)
                p_top = to_world(0.0, 0.0, 0.32)
                lo = make_cylinder_between(f"{oid}_leg_{k}", p_bot, p_top, 0.012, 0.014, mats[r_fm], col, segments=14)
                tag_mesh(lo, "object", oid, r_fs, r_fm)
                lcyl(f"wheel_{k}", "frame", math.cos(a) * leg_r, math.sin(a) * leg_r, 0.0, 0.022, 0.022, 0.045, segs=12)
            # Telescoping vertical steel column
            lcyl("pole_low", "frame", 0.0, 0.0, 0.20, 0.018, 0.018, pole_h * 0.55, segs=18)
            lcyl("pole_hi", "frame", 0.0, 0.0, 0.20 + pole_h * 0.52, 0.012, 0.012, pole_h * 0.50, segs=16)
            # Strobe housing + modifier aimed slightly downward (-Y local)
            hz = h - 0.32
            if head_style == "octabox":
                # Large octagonal studio softbox with glowing white diffusion front!
                lcyl("octa_body", "shade", 0.0, 0.16, hz, 0.09, 0.42, 0.34, segs=8, extra_rot=(math.radians(108), 0, 0), fb="frame")
                diff_pos = to_world(0.0, -0.16, hz - 0.10)
                d_obj = make_cylinder(f"{oid}_diff", diff_pos, 0.40, 0.40, 0.016, mats["warm_led_strip"], col, segments=8, rot_euler=(math.radians(108), 0, yaw_rad))
                tag_mesh(d_obj, "object", oid, "shade", "warm_led_strip")
            else:
                # Studio softbox / Fresnel lamp with barn doors
                lbox("lamp_body", "shade", 0.0, 0.08, hz - 0.10, 0.22, 0.28, 0.22, bevel=0.012, extra_rot=(math.radians(-16), 0, 0), fb="frame")
                lbox("softbox_back", "shade", 0.0, -0.06, hz - 0.20, 0.52, 0.18, 0.44, bevel=0.015, extra_rot=(math.radians(-16), 0, 0), fb="frame")
                diff_pos = to_world(0.0, -0.16, hz - 0.02)
                d_obj = make_box(f"{oid}_diff", diff_pos, (0.48, 0.014, 0.40), mats["warm_led_strip"], col, rot_euler=(math.radians(-16), 0, yaw_rad), bevel_w=0.0)
                tag_mesh(d_obj, "object", oid, "shade", "warm_led_strip")

        elif preset == "studio_reflector":
            # Tall mobile studio reflector flag / privacy divider screen on wheeled T-frame!
            for idx_s, side in enumerate((-1, 1)):
                lx = side * (w * 0.5 - 0.03)
                lbox(f"foot_{idx_s}", "frame", lx, 0.0, 0.045, 0.04, d, 0.035, bevel=0.004)
                lcyl(f"whF_{idx_s}", "frame", lx, -d * 0.45, 0.0, 0.020, 0.020, 0.045, segs=12)
                lcyl(f"whB_{idx_s}", "frame", lx, d * 0.45, 0.0, 0.020, 0.020, 0.045, segs=12)
                lbox(f"post_{idx_s}", "frame", lx, 0.0, 0.08, 0.032, 0.032, h - 0.08, bevel=0.003)
            lbox("top_rail", "frame", 0.0, 0.0, h - 0.035, w, 0.032, 0.032, bevel=0.003)
            lbox("bot_rail", "frame", 0.0, 0.0, 0.14, w, 0.032, 0.032, bevel=0.003)
            lbox("panel", "panel", 0.0, 0.0, 0.16, w - 0.07, 0.026, h - 0.20, bevel=0.004, fb="frame")

        elif preset == "studio_truss":
            # Overhead matte-black rectangular lighting track/truss with directional spotlights (Page 8)!
            bar_z = h - 0.16
            bt = 0.042
            # 4 perimeter track bars + 4 suspension rods to ceiling
            lbox("barN", "frame", 0.0, d * 0.5 - bt * 0.5, bar_z, w, bt, bt, bevel=0.003)
            lbox("barS", "frame", 0.0, -d * 0.5 + bt * 0.5, bar_z, w, bt, bt, bevel=0.003)
            lbox("barW", "frame", -w * 0.5 + bt * 0.5, 0.0, bar_z, bt, d, bt, bevel=0.003)
            lbox("barE", "frame", w * 0.5 - bt * 0.5, 0.0, bar_z, bt, d, bt, bevel=0.003)
            for idx_r, (rx, ry) in enumerate((
                (-w * 0.45, -d * 0.45), (w * 0.45, -d * 0.45),
                (-w * 0.45, d * 0.45), (w * 0.45, d * 0.45),
            )):
                lcyl(f"rod_{idx_r}", "frame", rx, ry, bar_z + bt, 0.009, 0.009, 0.18, segs=12)
            # 12 sleek black directional studio track spots around the rectangle!
            spot_idx = 0
            for frac in (-0.32, 0.0, 0.32):
                for sy_s in (-1, 1):
                    lcyl(f"spot_{spot_idx}", "frame", w * frac, sy_s * (d * 0.5 - bt * 0.5), bar_z - 0.15, 0.042, 0.046, 0.14, segs=16, extra_rot=(math.radians(sy_s * 28), 0, 0))
                    spot_idx += 1
                for sx_s in (-1, 1):
                    lcyl(f"spot_{spot_idx}", "frame", sx_s * (w * 0.5 - bt * 0.5), d * frac, bar_z - 0.15, 0.042, 0.046, 0.14, segs=16, extra_rot=(0, math.radians(-sx_s * 28), 0))
                    spot_idx += 1

        elif preset == "studio_curtain":
            # Ceiling-mounted black track + floor-to-ceiling draped studio blackout curtain (Page 8)!
            track_only = bool((obj_spec.get("params") or {}).get("track_only", False))
            lbox("track", "frame", 0.0, 0.0, h - 0.032, w, 0.036, 0.032, bevel=0.003)
            if not track_only:
                r_cs, r_cm = resolve_slot("curtain", "frame")
                u_v = Vector((ca, sa, 0.0))
                n_v = Vector((-sa, ca, 0.0))
                orig = Vector(to_world(-w * 0.5, 0.0, 0.015))
                folds = max(5, int(round(w * 6.5)))
                co = make_draped_curtain(f"{oid}_drape", orig, u_v, n_v, w, h - 0.06, mats[r_cm], col, folds=folds, depth=0.09)
                tag_mesh(co, "object", oid, r_cs, r_cm)

        elif preset == "coffee_station":
            # Warm oak cabinetry + dark counter + upper backlit wood shelves + espresso machine & grinder (Page 9)!
            counter_h = 0.90
            top_t = 0.042
            plinth_h = 0.09
            lbox("plinth", "frame", 0.0, 0.03, 0.0, w - 0.02, d - 0.06, plinth_h, bevel=0.002, fb="front")
            n_doors = max(3, int(round(w / 0.52)))
            dw = (w - 0.02) / n_doors
            for i in range(n_doors):
                dx_c = -w * 0.5 + 0.01 + dw * (i + 0.5)
                lbox(f"cab_{i}", "front", dx_c, 0.0, plinth_h, dw - 0.008, d - 0.02, counter_h - top_t - plinth_h, bevel=0.004)
            lbox("top", "countertop", 0.0, 0.0, counter_h - top_t, w, d, top_t, bevel=0.005)
            # Back wood display panel + top canopy cornice with warm LED strip + 3 floating display shelves!
            sh_w = w - 0.12
            sh_d = 0.24
            lbox("backpanel", "shelves", 0.0, d * 0.5 - 0.018, counter_h, sh_w, 0.032, h - counter_h, bevel=0.003, fb="front")
            lbox("canopy", "shelves", 0.0, d * 0.5 - 0.18, h - 0.055, w, 0.36, 0.055, bevel=0.005, fb="front")
            led_pos = to_world(0.0, d * 0.5 - 0.24, h - 0.062)
            lo_led = make_box(f"{oid}_led", led_pos, (sh_w - 0.08, 0.024, 0.008), mats["warm_led_strip"], col, rot_euler=(0, 0, yaw_rad), bevel_w=0.0)
            tag_mesh(lo_led, "object", oid, "shelves", "warm_led_strip")
            for s_idx, sz in enumerate((counter_h + 0.56, counter_h + 0.90, counter_h + 1.22)):
                lbox(f"shelf_{s_idx}", "shelves", 0.0, d * 0.5 - sh_d * 0.5 - 0.02, sz, sh_w - 0.06, sh_d, 0.028, bevel=0.003, fb="front")
                # Neat row of white porcelain cups & coffee boxes on display shelves
                for c_i in range(6):
                    cx_item = -sh_w * 0.40 + c_i * (sh_w * 0.80 / 5.0)
                    if (c_i + s_idx) % 2 == 0:
                        lbox(f"box_{s_idx}_{c_i}", "cups", cx_item, d * 0.5 - 0.11, sz + 0.028, 0.11, 0.08, 0.17, bevel=0.003, fb="countertop")
                    else:
                        lcyl(f"cup_{s_idx}_{c_i}", "cups", cx_item, d * 0.5 - 0.10, sz + 0.028, 0.036, 0.044, 0.085, segs=16, fb="countertop")
            # Commercial stainless espresso machine (skip built-in proxy when a dedicated 3D espresso asset sits on top!)
            if not obj_params.get("no_espresso"):
                lbox("esp_back", "espresso", -0.05, 0.10, counter_h, 0.68, 0.26, 0.46, bevel=0.010, fb="hardware")
                lbox("esp_hood", "espresso", -0.05, -0.04, counter_h + 0.28, 0.68, 0.42, 0.18, bevel=0.010, fb="hardware")
                lbox("esp_tray", "espresso", -0.05, -0.14, counter_h, 0.66, 0.24, 0.075, bevel=0.004, fb="hardware")
                lbox("esp_grate", "hardware", -0.05, -0.15, counter_h + 0.075, 0.60, 0.18, 0.012, bevel=0.002)
                lbox("esp_rail", "espresso", -0.05, 0.02, counter_h + 0.46, 0.64, 0.38, 0.032, bevel=0.004, fb="hardware")
                for g_i, gx in enumerate((-0.21, 0.11)):
                    lcyl(f"grp_{g_i}", "hardware", gx, -0.12, counter_h + 0.22, 0.042, 0.045, 0.065, segs=18)
                    lbox(f"pf_{g_i}", "hardware", gx, -0.22, counter_h + 0.22, 0.026, 0.14, 0.024, bevel=0.004)
                    lcyl(f"ecup_{g_i}", "cups", gx, -0.13, counter_h + 0.085, 0.028, 0.034, 0.062, segs=14, fb="countertop")
            # Coffee grinder to the left of espresso machine
            lbox("grinder_b", "hardware", -0.64, 0.04, counter_h, 0.18, 0.22, 0.30, bevel=0.008)
            lcyl("grinder_hop", "glass_arch", -0.64, 0.04, counter_h + 0.30, 0.055, 0.095, 0.20, segs=20, fb="hardware")
            # Cup stack + kettle on right side
            lcyl("kettle", "espresso", 0.66, 0.04, counter_h, 0.085, 0.068, 0.24, segs=20, fb="hardware")
            lbox("microwave", "hardware", 0.98, 0.04, counter_h, 0.46, 0.34, 0.28, bevel=0.008)

        elif preset == "printer_station":
            # Professional wide-format photo printer / studio MFP press (Page 7 collage!)
            stand_h = h * 0.42
            lbox("base", "frame", 0.0, 0.0, 0.0, w - 0.06, d - 0.06, stand_h, bevel=0.006)
            lbox("body", "front", 0.0, 0.0, stand_h, w, d, h * 0.42, bevel=0.010)
            lbox("scanner", "front", 0.0, 0.02, stand_h + h * 0.42, w - 0.04, d - 0.06, h * 0.12, bevel=0.008)
            # Paper input trays & dark output slot on front (-Y)
            lbox("tray1", "hardware", 0.0, -d * 0.5 - 0.005, stand_h * 0.28, w * 0.72, 0.02, stand_h * 0.32, bevel=0.003, fb="frame")
            lbox("tray2", "hardware", 0.0, -d * 0.5 - 0.005, stand_h * 0.66, w * 0.72, 0.02, stand_h * 0.26, bevel=0.003, fb="frame")
            lbox("out_slot", "hardware", 0.0, -d * 0.5 - 0.008, stand_h + h * 0.22, w * 0.78, 0.03, 0.10, bevel=0.003, fb="frame")
            lbox("ctrl_pnl", "hardware", w * 0.30, -d * 0.5 - 0.025, stand_h + h * 0.46, 0.24, 0.05, 0.11, bevel=0.005, extra_rot=(math.radians(32), 0, 0), fb="frame")

        elif preset == "desk_loft":
            # Loft coworking workstation: light oak tabletop, deep black box apron, tubular legs, perforated shelf, desk lamp & monitor (Page 9)!
            top_t = 0.034
            apron_h = 0.135
            lbox("top", "top", 0.0, 0.0, h - top_t, w, d, top_t, bevel=0.005)
            lbox("apron", "frame", 0.0, 0.0, h - top_t - apron_h, w - 0.015, d - 0.015, apron_h, bevel=0.004)
            # Slim tubular black steel frame legs (4 corners + middle divider posts + perforated under-shelf)
            lt = 0.024
            for idx_x, lx in enumerate((-w * 0.5 + 0.025, -w * 0.16, w * 0.16, w * 0.5 - 0.025)):
                lbox(f"postF_{idx_x}", "legs", lx, -d * 0.5 + 0.025, 0.0, lt, lt, h - top_t - apron_h, bevel=0.003, fb="frame")
                lbox(f"postB_{idx_x}", "legs", lx, d * 0.5 - 0.025, 0.0, lt, lt, h - top_t - apron_h, bevel=0.003, fb="frame")
            lbox("rail_botF", "legs", 0.0, -d * 0.5 + 0.025, 0.014, w - 0.04, lt, lt, bevel=0.003, fb="frame")
            lbox("rail_botB", "legs", 0.0, d * 0.5 - 0.025, 0.014, w - 0.04, lt, lt, bevel=0.003, fb="frame")
            lbox("shelf_low", "frame", 0.0, 0.0, 0.34, w - 0.05, d - 0.08, 0.095, bevel=0.003)
            # Curved slim black LED desk lamp + sleek monitor/laptop (skip when dedicated 3D models sit on top!)
            if not obj_params.get("no_props"):
                lbox("mon_base", "legs", 0.0, 0.14, h, 0.18, 0.14, 0.014, bevel=0.003, fb="frame")
                lbox("mon_neck", "legs", 0.0, 0.16, h + 0.014, 0.04, 0.03, 0.18, bevel=0.003, fb="frame")
                lbox("mon_scr", "legs", 0.0, 0.14, h + 0.14, 0.56, 0.022, 0.34, bevel=0.004, fb="frame")
                lcyl("lamp_base", "legs", w * 0.36, 0.12, h, 0.055, 0.055, 0.016, segs=18, fb="frame")
                lcyl("lamp_stem", "legs", w * 0.36, 0.12, h + 0.016, 0.010, 0.008, 0.38, segs=12, extra_rot=(math.radians(14), 0, 0), fb="frame")
                lbox("lamp_head", "legs", w * 0.34, 0.02, h + 0.38, 0.036, 0.22, 0.018, bevel=0.004, fb="frame")

        elif preset == "darkroom_wetbench":
            # Film darkroom wet bench (2500x800mm): chemical sink, tap, 3 developing trays, and vertical photo enlarger (Pages 6 & 13)!
            bench_h = 0.88
            top_t = 0.042
            lbox("base", "front", 0.0, 0.02, 0.08, w - 0.02, d - 0.04, bench_h - top_t - 0.08, bevel=0.004)
            lbox("plinth", "frame", 0.0, 0.04, 0.0, w - 0.04, d - 0.08, 0.08, bevel=0.002)
            lbox("top", "countertop", 0.0, 0.0, bench_h - top_t, w, d, top_t, bevel=0.005)
            # Deep stainless darkroom sink on left/center + gooseneck tap
            lbox("sink", "hardware", -w * 0.24, 0.0, bench_h - 0.005, 0.72, 0.54, 0.024, bevel=0.005)
            lcyl("tap_v", "hardware", -w * 0.24, 0.28, bench_h, 0.016, 0.013, 0.32, segs=16)
            lbox("tap_sp", "hardware", -w * 0.24, 0.16, bench_h + 0.30, 0.024, 0.22, 0.022, bevel=0.004)
            # 3 chemical developing trays (developer / stop / fixer)
            for t_i, tx in enumerate((-0.18, 0.16, 0.50)):
                lbox(f"tray_{t_i}", "trays", tx, -0.02, bench_h, 0.28, 0.36, 0.055, bevel=0.005, fb="countertop")
            # Classic analog film enlarger (фотоувеличитель, Page 6!) on right side of bench!
            ex = w * 0.36
            lbox("enl_base", "trays", ex, 0.02, bench_h, 0.44, 0.48, 0.032, bevel=0.004, fb="frame")
            lcyl("enl_col", "hardware", ex, 0.22, bench_h + 0.03, 0.024, 0.024, 0.72, segs=16, extra_rot=(math.radians(10), 0, 0), fb="frame")
            lbox("enl_head", "enlarger", ex, 0.02, bench_h + 0.46, 0.22, 0.24, 0.22, bevel=0.008, fb="frame")
            lcyl("enl_lens", "hardware", ex, 0.02, bench_h + 0.34, 0.032, 0.048, 0.12, segs=16, fb="frame")
            # Red darkroom safelight lamp mounted above bench!
            lbox("safelight_body", "frame", 0.0, d * 0.38, bench_h + 0.78, 0.24, 0.14, 0.16, bevel=0.006)
            sl_pos = to_world(0.0, d * 0.30, bench_h + 0.85)
            sl_mat = mats.get("emissive_red_safelight", mats["warm_led_strip"])
            so = make_box(f"{oid}_safeglow", sl_pos, (0.20, 0.015, 0.12), sl_mat, col, rot_euler=(0, 0, yaw_rad), bevel_w=0.0)
            tag_mesh(so, "object", oid, "enlarger", getattr(sl_mat, "name", ""))

        elif preset == "round_coffee_table":
            # Round matte-black coffee table with crossed slender legs (Page 7 collage!)
            top_t = 0.026
            r = min(w, d) * 0.5
            lcyl("top", "top", 0.0, 0.0, h - top_t, r, r, top_t, segs=36, fb="frame")
            r_ls, r_lm = resolve_slot("legs", "frame")
            for k in range(3):
                a = math.radians(k * 120)
                a_opp = a + math.pi
                p_bot = to_world(math.cos(a) * r * 0.72, math.sin(a) * r * 0.72, 0.0)
                p_top = to_world(math.cos(a_opp) * r * 0.42, math.sin(a_opp) * r * 0.42, h - top_t)
                lo = make_cylinder_between(f"{oid}_leg_{k}", p_bot, p_top, 0.013, 0.013, mats[r_lm], col, segments=16)
                tag_mesh(lo, "object", oid, r_ls, r_lm)

        elif preset == "wardrobe_slatted":
            # Warm natural wood slatted/paneled wardrobe (Page 7 right edge!)
            lbox("carcass", "front", 0.0, 0.01, 0.04, w, d - 0.02, h - 0.04, bevel=0.005)
            lbox("plinth", "frame", 0.0, 0.03, 0.0, w - 0.04, d - 0.06, 0.04, bevel=0.002, fb="front")
            n_slats = max(12, int(round(w / 0.095)))
            sw = (w - 0.04) / n_slats
            for s_i in range(n_slats):
                sx = -w * 0.5 + 0.02 + (s_i + 0.5) * sw
                lbox(f"slat_{s_i}", "front", sx, -d * 0.5 + 0.012, 0.05, sw * 0.78, 0.024, h - 0.06, bevel=0.003)

        elif preset == "coat_rack":
            # Minimalist matte-black freestanding coat stand
            lcyl("base", "frame", 0.0, 0.0, 0.0, w * 0.42, w * 0.36, 0.026, segs=28)
            lcyl("pole", "frame", 0.0, 0.0, 0.026, 0.018, 0.015, h - 0.04, segs=18)
            r_fs, r_fm = resolve_slot("frame")
            for k in range(6):
                a = math.radians(k * 60)
                z0 = h - 0.34 + (k % 2) * 0.14
                p0 = to_world(0.0, 0.0, z0)
                p1 = to_world(math.cos(a) * 0.17, math.sin(a) * 0.17, z0 + 0.14)
                ho = make_cylinder_between(f"{oid}_hook_{k}", p0, p1, 0.008, 0.007, mats[r_fm], col, segments=12)
                tag_mesh(ho, "object", oid, r_fs, r_fm)

        elif preset == "bench_entry":
            # Compact upholstered bench or narrow side console
            if h > 0.65:
                # Narrow side cabinet/console (e.g. 386x800mm coffee side console!)
                lbox("top", "top", 0.0, 0.0, h - 0.032, w, d, 0.032, bevel=0.005, fb="front")
                lbox("body", "front", 0.0, 0.0, 0.12, w - 0.015, d - 0.02, h - 0.152, bevel=0.004, fb="top")
                for i_l, (lx, ly) in enumerate((
                    (-w * 0.44, -d * 0.38), (w * 0.44, -d * 0.38),
                    (-w * 0.44, d * 0.38), (w * 0.44, d * 0.38),
                )):
                    lcyl(f"leg_{i_l}", "legs", lx, ly, 0.0, 0.014, 0.016, 0.12, segs=14, fb="frame")
            else:
                seat_t = 0.09
                for i_l, (lx, ly) in enumerate((
                    (-w * 0.44, -d * 0.38), (w * 0.44, -d * 0.38),
                    (-w * 0.44, d * 0.38), (w * 0.44, d * 0.38),
                )):
                    lcyl(f"leg_{i_l}", "legs", lx, ly, 0.0, 0.013, 0.016, h - seat_t, segs=16, fb="frame")
                lbox("frame_r", "frame", 0.0, 0.0, h - seat_t - 0.025, w - 0.04, d - 0.04, 0.025, bevel=0.003, fb="legs")
                lcush("seat", "upholstery", 0.0, 0.0, h - seat_t, w, d, seat_t, puff=0.06, wrinkle=0.003)

        elif preset == "potted_ficus":
            # Tall ceramic cylindrical planter + multi-stem lush Ficus elastica leaves (Page 9 collage!)
            pot_h = h * 0.28
            pot_r = min(w, d) * 0.30
            lcyl("pot", "pot", 0.0, 0.0, 0.0, pot_r * 0.88, pot_r, pot_h, segs=28, fb="frame")
            lcyl("soil", "frame", 0.0, 0.0, pot_h - 0.03, pot_r * 0.92, pot_r * 0.92, 0.02, segs=20)
            r_ps, r_pm = resolve_slot("plant", "frame")
            r_ss, r_sm = resolve_slot("frame", "plant")
            stems = [(0.0, 0.0, h * 0.92), (-0.07, 0.05, h * 0.78), (0.08, -0.04, h * 0.82)]
            for s_idx, (sx, sy, sh) in enumerate(stems):
                p0 = to_world(sx * 0.35, sy * 0.35, pot_h - 0.02)
                p1 = to_world(sx, sy, sh)
                st = make_cylinder_between(f"{oid}_stem_{s_idx}", p0, p1, 0.015, 0.008, mats[r_sm], col, segments=10)
                tag_mesh(st, "object", oid, r_ss, r_sm)
                # Spiral cluster of glossy broad oval ficus leaves along upper 65% of stem
                for l_i in range(9):
                    frac = 0.30 + 0.70 * (l_i / 8.0)
                    ang = l_i * 2.39996 + s_idx * 1.4
                    lz = pot_h + (sh - pot_h) * frac
                    lr = 0.09 + 0.14 * (1.0 - abs(frac - 0.62))
                    lx = sx * frac + math.cos(ang) * lr
                    ly = sy * frac + math.sin(ang) * lr
                    lpos = to_world(lx, ly, lz)
                    lrot = (math.radians(24 + (l_i % 3) * 10), math.radians(-12), yaw_rad + ang)
                    lo = make_soft_cushion(f"{oid}_leaf_{s_idx}_{l_i}", lpos, (0.20, 0.105, 0.012), mats[r_pm], col, rot_euler=lrot, bevel_frac=0.35, subsurf=1, puff=0.04, wrinkle=0.001)
                    tag_mesh(lo, "object", oid, r_ps, r_pm)

        elif preset == "gallery_wall":
            # Framed B&W photomural OR fashion poster gallery mapped 1:1 on front face!
            ft = 0.024
            lbox("frame", "frame", 0.0, 0.0, 0.0, w, d, h, bevel=0.003)
            r_as, r_am = resolve_slot("artwork", "frame")
            pw = max(0.1, w - 2.0 * ft)
            ph = max(0.1, h - 2.0 * ft)
            pos = to_world(0.0, -d * 0.5 - 0.004, ft + ph * 0.5)
            ao = make_box(f"{oid}_art", pos, (pw, 0.008, ph), mats[r_am], col, rot_euler=(0.0, 0.0, yaw_rad), bevel_w=0.0, uv_tile=(pw, ph))
            tag_mesh(ao, "object", oid, r_as, r_am)

        elif preset == "stool_studio":
            # Minimalist studio posing stool OR graphic cylindrical pouf (Pages 8 & 9!)
            style = (obj_spec.get("params") or {}).get("style", "stool")
            if style == "pouf":
                r = min(w, d) * 0.5
                lcyl("pouf_body", "upholstery", 0.0, 0.0, 0.0, r, r, h, segs=32, fb="frame")
            else:
                r = min(w, d) * 0.44
                lcyl("seat", "upholstery", 0.0, 0.0, h - 0.045, r, r, 0.045, segs=28, fb="frame")
                r_ls, r_lm = resolve_slot("legs", "frame")
                for k in range(3):
                    a = math.radians(k * 120)
                    p_bot = to_world(math.cos(a) * r * 1.05, math.sin(a) * r * 1.05, 0.0)
                    p_top = to_world(math.cos(a) * r * 0.58, math.sin(a) * r * 0.58, h - 0.04)
                    lo = make_cylinder_between(f"{oid}_leg_{k}", p_bot, p_top, 0.013, 0.016, mats[r_lm], col, segments=14)
                    tag_mesh(lo, "object", oid, r_ls, r_lm)

        elif preset == "ceiling_slats":
            # Warm wood acoustic slatted ceiling with linear warm LED channels (Page 9)!
            # Tagged as hf_kind="ceiling" so Dollhouse mode hides it cleanly along with ceiling_main!
            r_ss, r_sm = resolve_slot("slats", "frame")
            n_slats = max(8, int(round(d / 0.16)))
            pitch = d / n_slats
            slat_y = pitch * 0.48
            for s_i in range(n_slats):
                ly = -d * 0.5 + (s_i + 0.5) * pitch
                pos = to_world(0.0, ly, h * 0.5)
                so = make_box(f"{oid}_slat_{s_i}", pos, (w, slat_y, h), mats[r_sm], col, rot_euler=(0.0, 0.0, yaw_rad), bevel_w=0.002)
                tag_mesh(so, "ceiling", "ceiling_main", "ceiling_material_id", r_sm)
            # 3 recessed linear LED channels running along Y
            for l_i, frac in enumerate((-0.30, 0.0, 0.30)):
                lpos = to_world(w * frac, 0.0, 0.008)
                lo = make_box(f"{oid}_led_{l_i}", lpos, (0.045, d - 0.4, 0.014), mats["warm_led_strip"], col, rot_euler=(0.0, 0.0, yaw_rad), bevel_w=0.0)
                tag_mesh(lo, "ceiling", "ceiling_main", "ceiling_material_id", "warm_led_strip")

        else:
            lbox("proxy", next(iter(slots.keys())), 0.0, 0.0, 0.0, w, d, h, bevel=0.008)


# ------------------------- Natural Daylight HDRI + Window Portal + Soft Interior Accents -------------------------

def build_lighting_and_world(room: dict, shared_pbr: dict[str, str], window_portals: list[dict], mats: dict, col) -> None:
    scene = bpy.context.scene
    world = bpy.data.worlds.new("ArchVizDaylightWorld")
    scene.world = world
    world.use_nodes = True
    wnt = world.node_tree
    wnt.nodes.clear()

    w_out = wnt.nodes.new("ShaderNodeOutputWorld")
    bg = wnt.nodes.new("ShaderNodeBackground")

    # 1. Real 2K CC0 Daylight Sky HDRI (or built-in physical Nishita Sky fallback!)
    hdri_path = shared_pbr.get("hdri_daylight_sky_2k")
    if hdri_path and Path(hdri_path).exists():
        tc = wnt.nodes.new("ShaderNodeTexCoord")
        mp = wnt.nodes.new("ShaderNodeMapping")
        mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(145.0))
        env = wnt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(hdri_path, check_existing=True)
        wnt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        wnt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        wnt.links.new(env.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 3.8
    else:
        sky = wnt.nodes.new("ShaderNodeTexSky")
        sky.sky_type = "NISHITA"
        sky.sun_disc = False
        sky.sun_elevation = math.radians(32.0)
        sky.sun_rotation = math.radians(155.0)
        sky.air_density = 1.1
        sky.dust_density = 1.2
        wnt.links.new(sky.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 1.15

    wnt.links.new(bg.outputs["Background"], w_out.inputs["Surface"])

    # 2. Warm slanted morning sunbeam falling diagonally across the interior from the window side!
    sun_data = bpy.data.lights.new(name="MorningSun", type="SUN")
    sun_data.energy = 6.2
    sun_data.color = (1.0, 0.94, 0.85)
    sun_data.angle = math.radians(4.5)  # soft realistic sun shadow penumbra
    sun_obj = bpy.data.objects.new(name="MorningSun", object_data=sun_data)
    if window_portals and sum(wp["inward"].x for wp in window_portals) / len(window_portals) > 0.6:
        # Windows are on the West wall (inward = +X): shine warm daylight diagonally East & slightly South!
        sun_obj.rotation_euler = (math.radians(58.0), math.radians(6.0), math.radians(-108.0))
    else:
        # Shine from south-southwest (+Y, +X into room through south window at Y=0!)
        sun_obj.rotation_euler = (math.radians(63.0), math.radians(6.0), math.radians(-22.0))
    link_obj(sun_obj, col)

    # 3. Genuine Cycles Window Portals (focuses HDRI sky rays cleanly into interior!)
    for wp in window_portals:
        pdata = bpy.data.lights.new(name=f"Portal_{wp['id']}", type="AREA")
        pdata.shape = "RECTANGLE"
        pdata.size = wp["width"]
        pdata.size_y = wp["height"]
        if hasattr(pdata, "cycles") and hasattr(pdata.cycles, "is_portal"):
            pdata.cycles.is_portal = True
        pobj = bpy.data.objects.new(name=f"Portal_{wp['id']}", object_data=pdata)
        pobj.location = wp["pos"]
        pobj.rotation_euler = wp["inward"].to_track_quat("-Z", "Y").to_euler()
        link_obj(pobj, col)

    # 4. Subtle sculpted interior lighting (NO flat office overhead flood — let window daylight + warm kitchen accents lead!)
    ceil_z = room["geometry"]["ceiling_height_mm"] / 1000.0
    for idx, lt in enumerate(room.get("lights", [])):
        lkind = lt["kind"]
        rgba = hex_to_linear_rgba(lt["color_hex"])
        pos = Vector([v / 1000.0 for v in lt["position_mm"]])

        if lkind == "area":
            # Soft sky-bounce booster outside window (adds luminous daylight depth without blowing out highlights)
            ldata = bpy.data.lights.new(name=f"SkyBounce_{lt['id']}", type="AREA")
            ldata.shape = "RECTANGLE"
            sw, sh = lt.get("size_mm", [2200, 1500])
            ldata.size = sw / 1000.0
            ldata.size_y = sh / 1000.0
            ldata.energy = 190.0
            ldata.color = (0.94, 0.97, 1.0)
            ldata.spread = math.radians(115.0)
            lobj = bpy.data.objects.new(name=f"SkyBounce_{lt['id']}", object_data=ldata)
            lobj.location = pos
            tgt = Vector([v / 1000.0 for v in lt["target_mm"]])
            lobj.rotation_euler = (tgt - pos).normalized().to_track_quat("-Z", "Y").to_euler()
            lobj.visible_camera = False
            link_obj(lobj, col)
        else:
            lid = lt["id"].lower()
            is_pendant = "pendant" in lid
            is_corridor = "corridor" in lid
            is_kitchen = "kitchen" in lid
            is_darkroom = "darkroom" in lid
            is_studio = "studio" in lid
            is_hall = "hall_" in lid or "reception" in lid or "print" in lid or "coffee" in lid
            # Keep living ceiling very subtle during daytime so window sunlight sculpts real shadows;
            # keep warm accents on pendants, kitchen worktop, deeper hallway, studio, and red darkroom!
            ldata = bpy.data.lights.new(name=f"Accent_{lt['id']}_{idx}", type="AREA")
            ldata.shape = "DISK"
            if is_darkroom:
                ldata.size = 0.42
                ldata.energy = 42.0 * float(lt.get("intensity", 1.0))
                ldata.spread = math.radians(150.0)
            elif is_studio:
                ldata.size = 0.70
                ldata.energy = 75.0 * float(lt.get("intensity", 1.0))
                ldata.spread = math.radians(110.0)
            elif is_hall:
                ldata.size = 0.55
                ldata.energy = 52.0 * float(lt.get("intensity", 1.0))
                ldata.spread = math.radians(135.0)
            elif is_pendant:
                ldata.size = 0.14
                ldata.energy = 24.0
                ldata.spread = math.radians(82.0)
            elif is_corridor:
                ldata.size = 0.28
                ldata.energy = 34.0
                ldata.spread = math.radians(118.0)
            elif is_kitchen:
                ldata.size = 0.28
                ldata.energy = 28.0
                ldata.spread = math.radians(118.0)
            else:  # living zone subtle fill
                ldata.size = 0.48
                ldata.energy = 16.0
                ldata.spread = math.radians(140.0)

            ldata.color = (rgba[0], rgba[1], rgba[2])
            lobj = bpy.data.objects.new(name=f"Accent_{lt['id']}_{idx}", object_data=ldata)
            lobj.location = pos
            if lt.get("target_mm"):
                tgt = Vector([v / 1000.0 for v in lt["target_mm"]])
                lobj.rotation_euler = (tgt - pos).normalized().to_track_quat("-Z", "Y").to_euler()
            else:
                lobj.rotation_euler = (0.0, 0.0, 0.0)
            lobj.visible_camera = False
            link_obj(lobj, col)

            # Subtle real recessed ceiling spot trim ring on the ceiling for kitchen/corridor/living spots!
            if not is_pendant and not is_darkroom and not is_studio and not is_hall:
                make_cylinder(f"trim_{lt['id']}", (pos.x, pos.y, ceil_z - 0.008), 0.048, 0.048, 0.008, mats["door_white_enamel"], col, segments=20)
                make_cylinder(f"bulb_{lt['id']}", (pos.x, pos.y, ceil_z - 0.010), 0.028, 0.028, 0.004, mats["warm_led_strip"], col, segments=16)


# ------------------------- Architectural 2-Point Camera + Compositor -------------------------

def setup_compositor(scene) -> None:
    """Add subtle photographic Glare (Fog Glow) on bright sunlit window & warm LED highlights."""
    scene.use_nodes = True
    nt = scene.node_tree
    nt.nodes.clear()

    rl = nt.nodes.new("CompositorNodeRLayers")
    glare = nt.nodes.new("CompositorNodeGlare")
    glare.glare_type = "FOG_GLOW"
    glare.quality = "HIGH"
    glare.threshold = 1.65
    glare.size = 7
    glare.mix = -0.86  # gentle subtle photographic bloom, never hazy!

    comp = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
    nt.links.new(glare.outputs["Image"], comp.inputs["Image"])


def setup_camera_and_render(room: dict, camera_id: str, job: dict, col) -> None:
    scene = bpy.context.scene
    cam_spec = room["cameras"][camera_id]

    cam_data = bpy.data.cameras.new(name=camera_id)
    cam_data.lens_unit = "FOV"
    cam_data.angle = math.radians(float(cam_spec["fov_deg"]))
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.clip_start = 0.05
    cam_data.clip_end = 100.0

    pos = Vector([v / 1000.0 for v in cam_spec["position_mm"]])
    tgt = Vector([v / 1000.0 for v in cam_spec["target_mm"]])

    # Strict Architectural 2-Point Perspective for normal eye-level views (razor-straight verticals via Shift Y!),
    # with smooth 3-point fallback if the user saved a steep downward/upward look angle from the 3D walkthrough.
    horiz_vec = Vector((tgt.x - pos.x, tgt.y - pos.y, 0.0))
    horiz_dist = max(horiz_vec.length, 0.1)
    dz = tgt.z - pos.z

    cam_obj = bpy.data.objects.new(name=camera_id, object_data=cam_data)
    cam_obj.location = pos
    res_w, res_h = int(job["resolution"][0]), int(job["resolution"][1])
    fov_h = math.radians(float(cam_spec["fov_deg"]))
    half_width_at_dist = horiz_dist * math.tan(fov_h * 0.5)

    if abs(dz) / horiz_dist <= 0.42:
        cam_obj.rotation_euler = horiz_vec.normalized().to_track_quat("-Z", "Y").to_euler()
        shift_y = max(-0.22, min(0.22, dz / (2.0 * half_width_at_dist)))
        cam_data.shift_y = shift_y
    else:
        cam_obj.rotation_euler = (tgt - pos).normalized().to_track_quat("-Z", "Y").to_euler()
        cam_data.shift_y = 0.0

    # Subtle architectural Depth of Field (f/7.1 focused on target distance)
    cam_data.dof.use_dof = True
    cam_data.dof.focus_distance = (tgt - pos).length
    cam_data.dof.aperture_fstop = 7.1

    link_obj(cam_obj, col)
    scene.camera = cam_obj

    # Cycles CPU + Intel OpenImageDenoise + Adaptive Sampling + AgX
    is_fast = job.get("quality") == "fast"
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = int(job["samples"])
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = float(job.get("adaptive_threshold", 0.02))
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    scene.cycles.denoising_prefilter = "FAST" if is_fast else "ACCURATE"
    scene.cycles.seed = 2026
    scene.cycles.use_animated_seed = False
    scene.cycles.sample_clamp_direct = 10.0
    scene.cycles.sample_clamp_indirect = 4.0
    scene.cycles.max_bounces = 4 if is_fast else 8
    scene.cycles.diffuse_bounces = 2 if is_fast else 4
    scene.cycles.glossy_bounces = 2 if is_fast else 4
    scene.cycles.transmission_bounces = 4 if is_fast else 6
    scene.cycles.transparent_max_bounces = 4 if is_fast else 6

    scene.render.resolution_x = res_w
    scene.render.resolution_y = res_h
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 15

    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Punchy"
    except Exception:
        try:
            scene.view_settings.look = "AgX - Medium High Contrast"
        except Exception:
            pass
    exp = float(cam_spec.get("exposure", 1.0))
    scene.view_settings.exposure = math.log2(max(exp, 0.1)) + 0.42

    setup_compositor(scene)
    scene.render.filepath = str(job["output_png"])
    bpy.ops.render.render(write_still=True)


def main() -> None:
    global _GLB_MODE
    job_path = parse_job_path()
    job = json.loads(job_path.read_text(encoding="utf-8"))
    room = job["room"]
    shared_pbr = job.get("shared_pbr", {})
    mode = job.get("mode", "render")
    _GLB_MODE = (mode == "export_glb")

    clear_scene()
    col = bpy.context.scene.collection
    mats = build_materials(room, job.get("textures", {}), shared_pbr, glb_mode=_GLB_MODE)

    mat_tiles = job.get("material_tiles_m", {})
    for fz in room["geometry"]["floor_zones"]:
        mid = fz["material_id"]
        tile_m = tuple(mat_tiles.get(mid, [1.0, 1.0]))
        f_obj = build_polygon_slab(
            f"floor_{fz['id']}",
            fz["polygon_mm"],
            fz["origin_mm"],
            float(fz.get("direction_deg", 0.0)),
            tile_m,
            fz.get("z_offset_mm", 0) / 1000.0,
            mats[mid],
            col,
            flip=False,
        )
        tag_mesh(f_obj, "floor", fz["id"], "material_id", mid)

    ceil_h = room["geometry"]["ceiling_height_mm"] / 1000.0
    ceil_mid = room["geometry"].get("ceiling_material_id", "ceiling_matte_white")
    ceil_mat = mats.get(ceil_mid, mats["ceiling_matte_white"])
    c_obj = build_polygon_slab("ceiling_main", room["geometry"]["polygon_mm"], [0, 0], 0.0, (1.0, 1.0), ceil_h, ceil_mat, col, flip=True)
    tag_mesh(c_obj, "ceiling", "ceiling_main", "ceiling_material_id", ceil_mid)

    window_portals = build_walls_and_openings(room, mats, col, mat_tiles=mat_tiles)
    build_furniture(room, mats, col, job.get("models", {}))

    if mode == "export_glb":
        # Deduplicate repeated imported-GLB textures (.001/.002) and downscale >768px textures so WebGL loads fast at 60 FPS!
        import re as _re
        canonical_imgs: dict[tuple[str, int, int], bpy.types.Image] = {}
        remap_imgs: dict[bpy.types.Image, bpy.types.Image] = {}
        for im in list(bpy.data.images):
            w_im, h_im = int(im.size[0]), int(im.size[1])
            if w_im <= 0 or h_im <= 0:
                continue
            base_nm = _re.sub(r"\.\d{3}$", "", im.name)
            key = (base_nm, w_im, h_im)
            if key in canonical_imgs:
                remap_imgs[im] = canonical_imgs[key]
            else:
                canonical_imgs[key] = im
        if remap_imgs:
            for m in bpy.data.materials:
                if m and m.use_nodes and m.node_tree:
                    for nd in m.node_tree.nodes:
                        if nd.type == "TEX_IMAGE" and nd.image in remap_imgs:
                            nd.image = remap_imgs[nd.image]
            for dup in list(remap_imgs.keys()):
                try:
                    bpy.data.images.remove(dup)
                except Exception:
                    pass
        for im in list(canonical_imgs.values()):
            try:
                w_im, h_im = int(im.size[0]), int(im.size[1])
                nm_l = im.name.lower()
                cap = 1024 if any(k in nm_l for k in ("lightbox", "fashion", "mural", "gallery")) else 768
                if max(w_im, h_im) > cap:
                    sc = cap / float(max(w_im, h_im))
                    nw = max(64, int(round(w_im * sc)))
                    nh = max(64, int(round(h_im * sc)))
                    im.scale(nw, nh)
                    im.pack()
            except Exception:
                pass

        out_glb = str(job["output_glb"])
        bpy.ops.export_scene.gltf(
            filepath=out_glb,
            export_format="GLB",
            export_extras=True,
            export_yup=True,
            export_apply=True,
            export_texcoords=True,
            export_normals=True,
            export_materials="EXPORT",
            export_image_format="JPEG",
            export_jpeg_quality=82,
        )
        return

    build_lighting_and_world(room, shared_pbr, window_portals, mats, col)
    setup_camera_and_render(room, job["camera_id"], job, col)


if __name__ == "__main__":
    main()
