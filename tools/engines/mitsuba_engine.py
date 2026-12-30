"""
Mitsuba 3 headless CPU path-tracing engine adapter for InteriorStudio.
Runs 100% offline on any x64 CPU (`scalar_rgb`), supports Unicode/Cyrillic paths,
fixed seed/exposure/lighting for exact before/after comparisons, and fast caching.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any

# Suppress noisy LLVM/CUDA probing warnings on non-CUDA / non-LLVM Windows machines
os.environ.setdefault("MI_DEFAULT_VARIANT", "scalar_rgb")

import mitsuba as mi
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..core.paths import get_studio_root, project_dir, rel_posix
from ..core.storage import get_catalog_asset_map, prune_preview_cache, sha256_json
from .geometry import MeshBuilder, add_furniture_object, add_wall_geometry, build_floor_zone_mesh
from .textures import build_mitsuba_bsdf, hex_to_rgb01, srgb_to_linear


def _ensure_variant() -> str:
    try:
        cur = mi.variant()
        if cur != "scalar_rgb":
            mi.set_variant("scalar_rgb")
    except Exception:
        mi.set_variant("scalar_rgb")
    return "scalar_rgb"


def _despike_fireflies(hdr: np.ndarray, threshold: float = 2.6) -> np.ndarray:
    """Suppress isolated Monte Carlo path-tracing firefly pixels via 3x3 luminance median clamp."""
    lum = 0.2126 * hdr[:, :, 0] + 0.7152 * hdr[:, :, 1] + 0.0722 * hdr[:, :, 2]
    pad = np.pad(lum, 1, mode="edge")
    neighbors = np.stack([
        pad[0:-2, 0:-2], pad[0:-2, 1:-1], pad[0:-2, 2:],
        pad[1:-1, 0:-2],                  pad[1:-1, 2:],
        pad[2:,   0:-2], pad[2:,   1:-1], pad[2:,   2:],
    ], axis=0)
    med = np.median(neighbors, axis=0)
    hi = np.maximum(med * threshold, med + 0.45)
    scale = np.where(lum > hi, hi / np.maximum(lum, 1e-6), 1.0).astype(np.float32)
    return hdr * scale[:, :, None]


def _aces_tonemap_srgb(hdr: np.ndarray, exposure: float = 1.0) -> np.ndarray:
    clean_hdr = _despike_fireflies(np.maximum(hdr.astype(np.float32), 0.0))
    arr = clean_hdr * float(exposure)
    a, b, c, d, e = 2.51, 0.03, 2.43, 0.59, 0.14
    mapped = np.clip((arr * (a * arr + b)) / (arr * (c * arr + d) + e), 0.0, 1.0)
    srgb = np.where(mapped <= 0.0031308, mapped * 12.92, 1.055 * (mapped ** (1.0 / 2.4)) - 0.055)
    return np.clip(srgb, 0.0, 1.0).astype(np.float32)


def _edge_preserving_denoise(img01: np.ndarray, sigma_color: float = 0.095) -> np.ndarray:
    """Fast pure-NumPy 3x3 bilateral filter that removes Monte Carlo grain while keeping edges sharp."""
    h, w, c = img01.shape
    padded = np.pad(img01, ((1, 1), (1, 1), (0, 0)), mode="edge")
    acc = np.zeros_like(img01, dtype=np.float32)
    wsum = np.zeros((h, w, 1), dtype=np.float32)
    inv_2sc2 = 1.0 / (2.0 * sigma_color * sigma_color)

    spatial_weights = [
        (0, 0, 1.0),
        (-1, 0, 0.65), (1, 0, 0.65), (0, -1, 0.65), (0, 1, 0.65),
        (-1, -1, 0.35), (-1, 1, 0.35), (1, -1, 0.35), (1, 1, 0.35),
    ]
    for dy, dx, sw in spatial_weights:
        nb = padded[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w, :]
        diff2 = np.sum((nb - img01) ** 2, axis=2, keepdims=True)
        wt = sw * np.exp(-diff2 * inv_2sc2)
        acc += nb * wt
        wsum += wt
    return np.clip(acc / np.maximum(wsum, 1e-6), 0.0, 1.0)


def _build_scene_graph(
    room: dict[str, Any],
    camera: dict[str, Any],
    studio_root: Path,
    asset_map: dict[str, str],
    spp: int,
    res_override: tuple[int, int] | None = None,
) -> dict[str, Any]:
    _ensure_variant()

    width, height = res_override or (int(camera["resolution"][0]), int(camera["resolution"][1]))
    cam_pos = [v / 1000.0 for v in camera["position_mm"]]
    cam_tgt = [v / 1000.0 for v in camera["target_mm"]]
    fov = float(camera["fov_deg"])

    scene: dict[str, Any] = {
        "type": "scene",
        "integrator": {
            "type": "path",
            "max_depth": 6,
            "rr_depth": 4,
        },
        "sensor": {
            "type": "perspective",
            "fov": fov,
            "fov_axis": "x",
            "near_clip": 0.05,
            "far_clip": 60.0,
            "to_world": mi.ScalarTransform4f().look_at(origin=cam_pos, target=cam_tgt, up=[0, 0, 1]),
            "sampler": {
                "type": "stratified",
                "sample_count": int(spp),
                "jitter": True,
            },
            "film": {
                "type": "hdrfilm",
                "width": width,
                "height": height,
                "rfilter": {"type": "gaussian"},
            },
        },
        # Soft daytime sky outside windows (soft sky blue so white PVC mullions read clearly!)
        "env_sky": {
            "type": "constant",
            "radiance": {"type": "rgb", "value": [0.75, 0.95, 1.25]},
        },
    }

    # 1. Compile all canonical materials + built-in fallback helper materials
    mat_tiles: dict[str, tuple[float, float]] = {}
    bsdf_cache: dict[str, Any] = {}
    materials = dict(room["materials"])
    # Ensure structural helper materials always exist
    defaults = {
        "metal_black": {"id": "metal_black", "name": "Black metal", "kind": "metal", "base_color_hex": "#222428", "roughness": 0.35, "metallic": 0.7},
        "door_white_enamel": {"id": "door_white_enamel", "name": "White enamel", "kind": "paint", "base_color_hex": "#F2F2EF", "roughness": 0.38, "metallic": 0.0},
        "fabric_curtain_linen": {"id": "fabric_curtain_linen", "name": "Sheer linen", "kind": "fabric", "base_color_hex": "#DDD9D1", "roughness": 0.92, "metallic": 0.0},
        "ceiling_matte_white": {"id": "ceiling_matte_white", "name": "Matte ceiling", "kind": "paint", "base_color_hex": "#F5F5F3", "roughness": 0.90, "metallic": 0.0},
    }
    for dk, dv in defaults.items():
        materials.setdefault(dk, dv)

    for mid, mspec in materials.items():
        bsdf_dict, phys_m = build_mitsuba_bsdf(mspec, studio_root, asset_map)
        bsdf_cache[mid] = mi.load_dict(bsdf_dict)
        mat_tiles[mid] = phys_m

    # 2. Accumulate meshes into material buckets
    buckets: dict[str, MeshBuilder] = {}
    geom = room["geometry"]
    ceil_h_m = geom["ceiling_height_mm"] / 1000.0

    # Group openings by wall_id
    ops_by_wall: dict[str, list[dict[str, Any]]] = {}
    for op in geom["openings"]:
        ops_by_wall.setdefault(op["wall_id"], []).append(op)

    for w in geom["walls"]:
        add_wall_geometry(w, ops_by_wall.get(w["id"], []), buckets, mat_tiles)

    # Floor zones (separate mesh per zone so world-space origin_mm & direction_deg are exact!)
    zone_meshes: list[tuple[str, MeshBuilder, str]] = []
    for fz in geom["floor_zones"]:
        mid = fz["material_id"]
        zm = build_floor_zone_mesh(fz, mat_tiles.get(mid, (1.0, 1.0)), z_m=fz.get("z_offset_mm", 0) / 1000.0, flip_normal=False)
        zone_meshes.append((f"floor_{fz['id']}", zm, mid))

    # Ceiling covering the full room polygon
    ceil_mat = geom.get("ceiling_material_id", "ceiling_matte_white")
    ceil_zone = {
        "polygon_mm": geom["polygon_mm"],
        "origin_mm": [0, 0],
        "direction_deg": 0.0,
    }
    ceil_mb = build_floor_zone_mesh(ceil_zone, (1.0, 1.0), z_m=ceil_h_m, flip_normal=True)
    zone_meshes.append(("ceiling_main", ceil_mb, ceil_mat))

    # Furniture & fixtures
    for obj in room["objects"]:
        add_furniture_object(obj, buckets, mat_tiles)

    def _make_mi_mesh(name: str, mb: MeshBuilder, bsdf_obj: Any) -> mi.Mesh:
        mesh = mi.Mesh(
            name,
            np.array(mb.tris, dtype=np.uint32),
            np.array(mb.verts, dtype=np.float32),
            np.zeros((0, 3), dtype=np.float32),
            np.array(mb.uvs, dtype=np.float32),
            face_normals=True,
        )
        mesh.set_bsdf(bsdf_obj)
        return mesh

    # Attach bucket meshes to scene
    for mid, mb in buckets.items():
        if not mb.tris:
            continue
        bsdf_obj = bsdf_cache.get(mid) or bsdf_cache["ceiling_matte_white"]
        scene[f"shape_{mid}"] = _make_mi_mesh(f"mesh_{mid}", mb, bsdf_obj)

    for name, mb, mid in zone_meshes:
        if not mb.tris:
            continue
        bsdf_obj = bsdf_cache.get(mid) or bsdf_cache["ceiling_matte_white"]
        scene[name] = _make_mi_mesh(name, mb, bsdf_obj)

    # 3. Lights (deterministic!)
    for idx, lt in enumerate(room["lights"]):
        lkind = lt["kind"]
        r, g, b = hex_to_rgb01(lt["color_hex"])
        lin = srgb_to_linear(np.array([r, g, b], dtype=np.float32))
        intensity = float(lt["intensity"])
        rad_rgb = [float(lin[0] * intensity), float(lin[1] * intensity), float(lin[2] * intensity)]

        if lkind == "area":
            pos = [v / 1000.0 for v in lt["position_mm"]]
            tgt = [v / 1000.0 for v in lt["target_mm"]]
            sw, sh = lt.get("size_mm", [600, 600])
            sw_m, sh_m = sw / 2000.0, sh / 2000.0
            # Rectangle emits along +Z in Mitsuba; align +Z toward (tgt - pos)
            # look_at aligns +Z toward target when origin=pos, target=tgt!
            up_vec = [0, 1, 0] if abs(tgt[2] - pos[2]) > 0.9 * math.dist(pos, tgt) else [0, 0, 1]
            xform = mi.ScalarTransform4f().look_at(origin=pos, target=tgt, up=up_vec) @ mi.ScalarTransform4f().scale([sw_m, sh_m, 1.0])
            scene[f"light_{lt['id']}_{idx}"] = {
                "type": "rectangle",
                "to_world": xform,
                "emitter": {"type": "area", "radiance": {"type": "rgb", "value": rad_rgb}},
            }
        elif lkind == "point":
            pos = [v / 1000.0 for v in lt["position_mm"]]
            scene[f"light_{lt['id']}_{idx}"] = {
                "type": "point",
                "position": pos,
                "intensity": {"type": "rgb", "value": rad_rgb},
            }

    return scene


def compute_render_cache_key(room: dict[str, Any], camera_id: str, quality: str, spp: int) -> str:
    """Deterministic cache key based on full room geometry/materials/lights + camera + render settings."""
    payload = {
        "geometry": room["geometry"],
        "materials": room["materials"],
        "objects": room["objects"],
        "lights": room["lights"],
        "camera": room["cameras"][camera_id],
        "quality": quality,
        "spp": spp,
        "engine": "mitsuba_scalar_rgb_v1",
    }
    return sha256_json(payload)[:16]


def render_preview(
    project_id: str,
    room: dict[str, Any],
    camera_id: str,
    quality: str = "draft",
    force: bool = False,
    root: Path | None = None,
    output_override: Path | None = None,
) -> dict[str, Any]:
    """
    Render a room from a named camera using Mitsuba 3 CPU path tracer.
    Automatically reuses cached PNG when scene, camera, light, and settings match!
    """
    base = (root or get_studio_root()).resolve()
    pdir = project_dir(project_id, base)
    if camera_id not in room["cameras"]:
        raise KeyError(f"Unknown camera '{camera_id}'. Available: {sorted(room['cameras'].keys())}")

    cam = room["cameras"][camera_id]
    if quality == "fast":
        spp = 25
        res = (560, 380)
    elif quality == "hq":
        spp = 100
        res = (int(cam["resolution"][0]), int(cam["resolution"][1]))
    else:  # default "draft" (clean balance for both dev PC and i7-8550U laptop!)
        spp = 49
        res = (720, 480)

    cache_key = compute_render_cache_key(room, camera_id, quality, spp)
    out_path = output_override or (pdir / "previews" / f"{room['room_id']}_{camera_id}_r{room['revision']}_{cache_key}.png")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not force:
        return {
            "ok": True,
            "cached": True,
            "engine": "mitsuba_scalar_rgb",
            "camera_id": camera_id,
            "revision": room["revision"],
            "quality": quality,
            "spp": spp,
            "resolution": list(res),
            "render_sec": 0.0,
            "image_path": rel_posix(out_path, base),
            "cache_key": cache_key,
        }

    asset_map = get_catalog_asset_map(base)
    t0 = time.perf_counter()
    scene_dict = _build_scene_graph(room, cam, base, asset_map, spp=spp, res_override=res)
    scene = mi.load_dict(scene_dict)
    # Fixed deterministic seed=2026 so before/after comparisons have IDENTICAL Monte Carlo sampling!
    hdr_img = mi.render(scene, seed=2026)
    elapsed = time.perf_counter() - t0

    srgb = _aces_tonemap_srgb(np.asarray(hdr_img), exposure=float(cam.get("exposure", 1.15)))
    clean = _edge_preserving_denoise(_edge_preserving_denoise(srgb, sigma_color=0.11), sigma_color=0.075)
    u8 = np.clip(clean * 255.0 + 0.5, 0, 255).astype(np.uint8)

    # Atomic PNG write via temp file in same dir
    tmp_png = out_path.with_suffix(".tmp.png")
    Image.fromarray(u8, mode="RGB").save(tmp_png, format="PNG", optimize=True)
    os.replace(tmp_png, out_path)

    eviction = prune_preview_cache(project_id, camera_id, base) if output_override is None else {"evicted": []}
    return {
        "ok": True,
        "cached": False,
        "engine": "mitsuba_scalar_rgb",
        "camera_id": camera_id,
        "revision": room["revision"],
        "quality": quality,
        "spp": spp,
        "resolution": list(res),
        "render_sec": round(elapsed, 2),
        "image_path": rel_posix(out_path, base),
        "cache_key": cache_key,
        "evicted_previews": eviction.get("evicted", []),
    }


def make_comparison_image(
    before_path: Path,
    after_path: Path,
    out_path: Path,
    before_label: str,
    after_label: str,
) -> dict[str, Any]:
    """Compose a side-by-side Before/After PNG with locked-camera pixel-difference metrics."""
    im_a = Image.open(before_path).convert("RGB")
    im_b = Image.open(after_path).convert("RGB")
    if im_a.size != im_b.size:
        im_b = im_b.resize(im_a.size, Image.Resampling.LANCZOS)

    arr_a = np.asarray(im_a, dtype=np.float32)
    arr_b = np.asarray(im_b, dtype=np.float32)
    abs_diff = np.mean(np.abs(arr_a - arr_b), axis=2)
    changed_ratio = float(np.mean(abs_diff > 6.0))
    mean_diff = float(np.mean(abs_diff))

    w, h = im_a.size
    header_h = 40
    gap = 12
    canvas = Image.new("RGB", (w * 2 + gap, h + header_h), (24, 26, 30))
    canvas.paste(im_a, (0, header_h))
    canvas.paste(im_b, (w + gap, header_h))

    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    for candidate in (r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"):
        if Path(candidate).exists():
            try:
                font = ImageFont.truetype(candidate, 18)
                break
            except Exception:
                pass
    draw.text((14, 10), before_label, fill=(235, 235, 240), font=font)
    draw.text((w + gap + 14, 10), after_label, fill=(255, 200, 110), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp.png")
    canvas.save(tmp, format="PNG", optimize=True)
    os.replace(tmp, out_path)
    return {
        "changed_pixel_ratio": round(changed_ratio, 4),
        "mean_l1_diff": round(mean_diff, 2),
        "size_px": [canvas.width, canvas.height],
    }


def export_room_obj(room: dict[str, Any], out_obj_path: Path, studio_root: Path) -> dict[str, Any]:
    """Export canonical room geometry to Wavefront OBJ (in meters, +Z up) for external 3D inspection."""
    buckets: dict[str, MeshBuilder] = {}
    mat_tiles = {mid: (1.0, 1.0) for mid in room["materials"]}
    geom = room["geometry"]
    ops_by_wall: dict[str, list[dict[str, Any]]] = {}
    for op in geom["openings"]:
        ops_by_wall.setdefault(op["wall_id"], []).append(op)
    for w in geom["walls"]:
        add_wall_geometry(w, ops_by_wall.get(w["id"], []), buckets, mat_tiles)
    for obj in room["objects"]:
        add_furniture_object(obj, buckets, mat_tiles)
    for fz in geom["floor_zones"]:
        zm = build_floor_zone_mesh(fz, (1.0, 1.0), z_m=0.0)
        b = buckets.setdefault(fz["material_id"], MeshBuilder())
        voff = len(b.verts)
        b.verts.extend(zm.verts)
        b.uvs.extend(zm.uvs)
        b.tris.extend([[t[0] + voff, t[1] + voff, t[2] + voff] for t in zm.tris])

    lines = ["# InteriorStudio canonical room export (meters, +Z up)\n"]
    v_offset = 1
    total_v, total_f = 0, 0
    for mid, mb in buckets.items():
        if not mb.tris:
            continue
        lines.append(f"g {mid}\n")
        for v in mb.verts:
            lines.append(f"v {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n")
        for vt in mb.uvs:
            lines.append(f"vt {vt[0]:.6f} {vt[1]:.6f}\n")
        for tri in mb.tris:
            i0, i1, i2 = tri[0] + v_offset, tri[1] + v_offset, tri[2] + v_offset
            lines.append(f"f {i0}/{i0} {i1}/{i1} {i2}/{i2}\n")
        v_offset += len(mb.verts)
        total_v += len(mb.verts)
        total_f += len(mb.tris)

    out_obj_path.parent.mkdir(parents=True, exist_ok=True)
    out_obj_path.write_text("".join(lines), encoding="utf-8")
    return {"obj_path": rel_posix(out_obj_path, studio_root), "vertices": total_v, "triangles": total_f}
