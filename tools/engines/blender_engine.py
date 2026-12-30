"""
Portable Blender 4.2 LTS Cycles CPU + OpenImageDenoise + HDRI + 2K PBR + AO + 2-Point ArchViz Camera adapter.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..core.paths import get_studio_root, project_dir, rel_posix
from ..core.storage import get_catalog_asset_map, prune_preview_cache, sha256_json


def find_blender_executable(root: Path | None = None) -> str | None:
    """Locate portable Blender inside InteriorStudio/runtime/blender first, then PATH/system."""
    base = (root or get_studio_root()).resolve()
    env_bin = os.environ.get("INTERIOR_BLENDER_BIN")
    if env_bin and Path(env_bin).exists():
        return str(Path(env_bin).resolve())

    for cand in (
        base / "runtime" / "blender" / "blender.exe",
        base / "runtime" / "blender" / "blender",
        base / "runtime" / "blender" / "Blender.app" / "Contents" / "MacOS" / "Blender",
    ):
        if cand.exists():
            return str(cand)

    found = shutil.which("blender")
    if found:
        return found
    for mac_or_linux in (
        Path("/Applications/Blender.app/Contents/MacOS/Blender"),
        Path("/usr/bin/blender"),
        Path("/usr/local/bin/blender"),
        Path("/snap/bin/blender"),
    ):
        if mac_or_linux.exists():
            return str(mac_or_linux)
    for sys_root in (Path(r"D:\Blender"), Path(r"C:\Program Files\Blender Foundation")):
        if sys_root.exists():
            exes = sorted(sys_root.rglob("blender.exe"))
            if exes:
                return str(exes[-1])
    return None


def _generate_octagon_pngs(
    out_albedo: Path,
    out_bump: Path,
    base_hex: str = "#ECE9E2",
    insert_hex: str = "#222428",
    grout_hex: str = "#BEB9B0",
    tile_mm: float = 200.0,
    insert_mm: float = 46.0,
    grout_mm: float = 2.2,
    res: int = 1024,
) -> None:
    if out_albedo.exists() and out_bump.exists():
        return
    rng = np.random.default_rng(20547)
    base_rgb = np.array([int(base_hex[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
    ins_rgb = np.array([int(insert_hex[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
    grout_rgb = np.array([int(grout_hex[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)

    coords = (np.arange(res, dtype=np.float32) + 0.5) * (tile_mm / res)
    xx, yy = np.meshgrid(coords, coords)
    dx_edge = np.minimum(xx, tile_mm - xx)
    dy_edge = np.minimum(yy, tile_mm - yy)
    half_diag = insert_mm / math.sqrt(2.0)
    corner_l1 = dx_edge + dy_edge

    noise = rng.normal(0.0, 2.2, size=(res, res, 1)).astype(np.float32)
    albedo = np.broadcast_to(base_rgb, (res, res, 3)).astype(np.float32) + noise
    bump = np.full((res, res), 235.0, dtype=np.float32) + noise[:, :, 0] * 1.2

    g_half = max(grout_mm * 0.5, 0.9)
    grout_mask = (dx_edge < g_half) | (dy_edge < g_half) | (np.abs(corner_l1 - half_diag) < grout_mm * 0.72)
    insert_mask = corner_l1 < (half_diag - grout_mm * 0.55)

    albedo[grout_mask] = grout_rgb + noise[grout_mask] * 0.4
    albedo[insert_mask] = ins_rgb + noise[insert_mask] * 0.5
    bump[grout_mask] = 55.0
    bump[insert_mask] = 220.0

    Image.fromarray(np.clip(albedo, 0, 255).astype(np.uint8), mode="RGB").save(out_albedo, format="PNG")
    Image.fromarray(np.clip(bump, 0, 255).astype(np.uint8), mode="L").save(out_bump, format="PNG")


def _generate_wood_pngs(
    out_albedo: Path,
    out_bump: Path,
    base_hex: str = "#9E8264",
    plank_width_mm: float = 150.0,
    planks_across: int = 6,
    res: int = 1024,
) -> tuple[float, float]:
    tile_w_mm = plank_width_mm * planks_across
    tile_l_mm = 1200.0
    if out_albedo.exists() and out_bump.exists():
        return (tile_w_mm / 1000.0, tile_l_mm / 1000.0)

    rng = np.random.default_rng(15014)
    base_rgb = np.array([int(base_hex[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
    img = np.zeros((res, res, 3), dtype=np.float32)
    bump = np.full((res, res), 220.0, dtype=np.float32)
    px_per_plank = res / planks_across

    for p in range(planks_across):
        x0 = int(round(p * px_per_plank))
        x1 = int(round((p + 1) * px_per_plank))
        w = max(1, x1 - x0)
        joint_y = int(((p * 0.37 + 0.21) % 1.0) * res)
        for y0, y1 in ((0, joint_y), (joint_y, res)):
            if y1 <= y0:
                continue
            tone = rng.uniform(-14.0, 14.0)
            warm = np.array([tone * 1.1, tone * 0.95, tone * 0.78], dtype=np.float32)
            xc = np.linspace(0, 1, w, dtype=np.float32)[None, :]
            yc = np.linspace(0, 1, y1 - y0, dtype=np.float32)[:, None]
            freq = rng.uniform(12.0, 24.0)
            phase = rng.uniform(0.0, 6.28)
            grain = np.sin(xc * freq + np.sin(yc * 6.0 + phase) * 0.8) * 6.0 + rng.normal(0.0, 1.8, size=(y1 - y0, w)).astype(np.float32)
            img[y0:y1, x0:x1, :] = base_rgb[None, None, :] + warm[None, None, :] + grain[:, :, None]
            bump[y0:y1, x0:x1] = 220.0 + grain * 2.0

        img[:, x0 : min(x0 + 3, res), :] *= 0.66
        bump[:, x0 : min(x0 + 3, res)] = 65.0
        img[max(0, joint_y - 2) : min(res, joint_y + 2), x0:x1, :] *= 0.68
        bump[max(0, joint_y - 2) : min(res, joint_y + 2), x0:x1] = 70.0

    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), mode="RGB").save(out_albedo, format="PNG")
    Image.fromarray(np.clip(bump, 0, 255).astype(np.uint8), mode="L").save(out_bump, format="PNG")
    return (tile_w_mm / 1000.0, tile_l_mm / 1000.0)


def _stage_ascii_file(src: Path, dst: Path) -> str:
    """Copy any Unicode-path asset into an ASCII temp path for Blender C++ loaders."""
    if not dst.exists():
        shutil.copy2(src, dst)
    return str(dst)


def _prepare_assets_for_blender(
    room: dict[str, Any],
    base: Path,
    asset_map: dict[str, str],
    tex_cache_dir: Path,
    max_tex_px: int = 0,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[float]], dict[str, str], dict[str, str]]:
    """
    Prepare all Unicode-safe local textures (albedo, normal, roughness), CC0 PBR shared maps,
    CC0 daylight HDRI, and optional .glb/.gltf/.obj/.blend models in ASCII temp dir.
    """
    tex_cache_dir.mkdir(parents=True, exist_ok=True)
    textures: dict[str, dict[str, Any]] = {}
    tiles_m: dict[str, list[float]] = {}
    shared_pbr: dict[str, str] = {}

    def _stage_img(src_path: Path, dst_path: Path, is_color: bool = True) -> str:
        if not dst_path.exists():
            im = Image.open(src_path)
            if max_tex_px and max(im.size) > max_tex_px:
                im.thumbnail((max_tex_px, max_tex_px), Image.Resampling.LANCZOS)
            if dst_path.suffix.lower() in (".jpg", ".jpeg"):
                im.convert("RGB").save(dst_path, format="JPEG", quality=88)
            else:
                im.convert("RGB" if is_color else "RGB").save(dst_path, format="PNG")
        return str(dst_path)

    # Stage shared CC0 HDRI & PBR maps if available in local library/assets/
    for aid in (
        "hdri_daylight_sky_2k",
        "pbr_linen_normal_2k", "pbr_linen_roughness_2k",
        "pbr_plaster_normal_2k", "pbr_plaster_roughness_2k",
        "pbr_stone_albedo_2k", "pbr_stone_normal_2k", "pbr_stone_roughness_2k",
    ):
        if aid in asset_map:
            src = base / asset_map[aid]
            if src.exists():
                shared_pbr[aid] = _stage_ascii_file(src, tex_cache_dir / f"{aid}{src.suffix.lower()}")

    for mid, ms in room["materials"].items():
        kind = ms["kind"]
        phys_mm = ms.get("physical_size_mm") or [1000.0, 1000.0]
        tiles_m[mid] = [float(phys_mm[0]) / 1000.0, float(phys_mm[1]) / 1000.0]

        tex_aid = ms.get("texture_asset_id")
        nor_aid = ms.get("normal_asset_id")
        rgh_aid = ms.get("roughness_asset_id")
        use_image = bool(tex_aid and not ms.get("reference_only", False) and tex_aid in asset_map)

        entry: dict[str, Any] = {}
        if use_image:
            src_img = base / asset_map[tex_aid]
            if src_img.exists():
                entry["albedo"] = _stage_img(src_img, tex_cache_dir / f"img_{mid}.png", is_color=True)
        elif kind == "tile_octagon":
            tile_mm = float(ms.get("tile_size_mm", 200.0))
            ins_mm = float(ms.get("insert_size_mm", 46.0))
            grout_mm = float(ms.get("grout_width_mm", 2.2))
            alb = tex_cache_dir / f"oct_{mid}_alb.png"
            bmp = tex_cache_dir / f"oct_{mid}_bmp.png"
            _generate_octagon_pngs(
                alb, bmp,
                base_hex=ms["base_color_hex"],
                insert_hex=ms.get("accent_color_hex", "#222428"),
                grout_hex=ms.get("grout_color_hex", "#BEB9B0"),
                tile_mm=tile_mm,
                insert_mm=ins_mm,
                grout_mm=grout_mm,
            )
            tiles_m[mid] = [tile_mm / 1000.0, tile_mm / 1000.0]
            entry = {"albedo": str(alb), "bump": str(bmp), "bump_strength": 0.16}
        elif kind == "wood_plank":
            pw = float(ms.get("plank_width_mm", 150.0))
            alb = tex_cache_dir / f"wood_{mid}_alb.png"
            bmp = tex_cache_dir / f"wood_{mid}_bmp.png"
            tw, tl = _generate_wood_pngs(alb, bmp, base_hex=ms["base_color_hex"], plank_width_mm=pw)
            tiles_m[mid] = [tw, tl]
            entry = {"albedo": str(alb), "bump": str(bmp), "bump_strength": 0.13}

        if nor_aid and nor_aid in asset_map:
            src_n = base / asset_map[nor_aid]
            if src_n.exists():
                entry["normal"] = _stage_img(src_n, tex_cache_dir / f"nor_{mid}.png", is_color=False)
        if rgh_aid and rgh_aid in asset_map:
            src_r = base / asset_map[rgh_aid]
            if src_r.exists():
                entry["roughness"] = _stage_img(src_r, tex_cache_dir / f"rgh_{mid}.png", is_color=False)

        if entry:
            textures[mid] = entry

    models: dict[str, str] = {}
    for obj in room.get("objects", []):
        maid = (obj.get("params") or {}).get("model_asset_id")
        if maid and maid in asset_map:
            mpath = base / asset_map[maid]
            if mpath.exists():
                models[maid] = _stage_ascii_file(mpath, tex_cache_dir / f"mdl_{maid}{mpath.suffix.lower()}")

    return textures, tiles_m, models, shared_pbr


def compute_blender_cache_key(room: dict[str, Any], camera_id: str, quality: str, samples: int, has_hdri: bool) -> str:
    payload = {
        "geometry": room["geometry"],
        "materials": room["materials"],
        "objects": room["objects"],
        "lights": room["lights"],
        "camera": room["cameras"][camera_id],
        "quality": quality,
        "samples": samples,
        "has_hdri": has_hdri,
        "engine": "blender_cycles_archviz_v4_4",
    }
    return sha256_json(payload)[:16]


def render_preview(
    project_id: str,
    room: dict[str, Any],
    camera_id: str,
    quality: str = "fast",
    force: bool = False,
    root: Path | None = None,
    output_override: Path | None = None,
) -> dict[str, Any]:
    """
    Render room via portable Blender 4.2 LTS Cycles CPU + OpenImageDenoise + HDRI + PBR + AO + 2-point camera.
    """
    base = (root or get_studio_root()).resolve()
    blender_exe = find_blender_executable(base)
    if not blender_exe:
        raise RuntimeError(
            "Portable Blender not found at runtime/blender/blender.exe and not installed in system PATH."
        )

    pdir = project_dir(project_id, base)
    if camera_id not in room["cameras"]:
        raise KeyError(f"Unknown camera '{camera_id}'. Available: {sorted(room['cameras'].keys())}")

    cam = room["cameras"][camera_id]
    if quality == "fast":
        samples = 36
        res = (640, 426)
        adaptive = 0.038
    elif quality == "hq":
        samples = 144
        res = (int(cam["resolution"][0]), int(cam["resolution"][1]))
        adaptive = 0.012
    else:  # "draft": balanced crisp ArchViz preview!
        samples = 80
        res = (840, 560)
        adaptive = 0.020

    asset_map = get_catalog_asset_map(base)
    has_hdri = "hdri_daylight_sky_2k" in asset_map
    cache_key = compute_blender_cache_key(room, camera_id, quality, samples, has_hdri)
    out_path = output_override or (pdir / "previews" / f"{room['room_id']}_{camera_id}_r{room['revision']}_b{cache_key}.png")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not force:
        return {
            "ok": True,
            "cached": True,
            "engine": "blender_cycles_oidn",
            "camera_id": camera_id,
            "revision": room["revision"],
            "quality": quality,
            "spp": samples,
            "resolution": list(res),
            "render_sec": 0.0,
            "image_path": rel_posix(out_path, base),
            "cache_key": cache_key,
        }

    worker_py = Path(__file__).resolve().parent / "blender_worker.py"
    tmp_work = Path(tempfile.mkdtemp(prefix="interior_b_"))
    try:
        tex_cache_dir = tmp_work / "tex"
        textures, tiles_m, models, shared_pbr = _prepare_assets_for_blender(room, base, asset_map, tex_cache_dir, max_tex_px=1024)
        tmp_png = tmp_work / "render.png"
        job = {
            "room": room,
            "camera_id": camera_id,
            "quality": quality,
            "samples": samples,
            "adaptive_threshold": adaptive,
            "resolution": list(res),
            "textures": textures,
            "material_tiles_m": tiles_m,
            "models": models,
            "shared_pbr": shared_pbr,
            "output_png": str(tmp_png),
        }
        job_json = tmp_work / "job.json"
        job_json.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")

        t0 = time.perf_counter()
        proc = subprocess.run(
            [
                blender_exe,
                "--background",
                "--factory-startup",
                "--python-exit-code", "1",
                "--python", str(worker_py),
                "--", str(job_json),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
        )
        elapsed = time.perf_counter() - t0
        if proc.returncode != 0 or not tmp_png.exists():
            tail = (proc.stderr or proc.stdout or "")[-1200:]
            raise RuntimeError(f"Blender Cycles render failed (rc={proc.returncode}): {tail}")

        staging_png = out_path.with_suffix(".tmp.png")
        shutil.copy2(tmp_png, staging_png)
        os.replace(staging_png, out_path)
    finally:
        shutil.rmtree(tmp_work, ignore_errors=True)

    eviction = prune_preview_cache(project_id, camera_id, base) if output_override is None else {"evicted": []}
    return {
        "ok": True,
        "cached": False,
        "engine": "blender_cycles_oidn",
        "camera_id": camera_id,
        "revision": room["revision"],
        "quality": quality,
        "spp": samples,
        "resolution": list(res),
        "render_sec": round(elapsed, 2),
        "image_path": rel_posix(out_path, base),
        "cache_key": cache_key,
        "evicted_previews": eviction.get("evicted", []),
    }


def compute_glb_cache_key(room: dict[str, Any]) -> str:
    payload = {
        "geometry": room["geometry"],
        "materials": room["materials"],
        "objects": room["objects"],
        "engine": "blender_glb_v3_pbr_opt",
    }
    return sha256_json(payload)[:16]


def export_viewer_glb(
    project_id: str,
    room: dict[str, Any],
    force: bool = False,
    root: Path | None = None,
) -> dict[str, Any]:
    """
    Export canonical room to a lightweight, textured, semantically tagged glTF 2.0 (.glb)
    for the offline interactive 3D walkthrough viewer (60 FPS on integrated GPU).
    """
    base = (root or get_studio_root()).resolve()
    blender_exe = find_blender_executable(base)
    if not blender_exe:
        raise RuntimeError(
            "Portable Blender not found at runtime/blender/blender.exe and not installed in system PATH."
        )

    pdir = project_dir(project_id, base)
    cache_key = compute_glb_cache_key(room)
    eng_dir = pdir / "engine"
    eng_dir.mkdir(parents=True, exist_ok=True)
    out_path = eng_dir / f"viewer_{room['room_id']}_r{room['revision']}_{cache_key}.glb"

    if out_path.exists() and not force:
        return {
            "ok": True,
            "cached": True,
            "glb_path": rel_posix(out_path, base),
            "cache_key": cache_key,
            "size_kb": round(out_path.stat().st_size / 1024.0, 1),
            "export_sec": 0.0,
        }

    # Prune old viewer GLBs for this room so cache stays tiny (keep latest only)
    for old_glb in eng_dir.glob(f"viewer_{room['room_id']}_*.glb"):
        if old_glb != out_path:
            old_glb.unlink(missing_ok=True)

    asset_map = get_catalog_asset_map(base)
    worker_py = Path(__file__).resolve().parent / "blender_worker.py"
    tmp_work = Path(tempfile.mkdtemp(prefix="interior_glb_"))
    try:
        tex_cache_dir = tmp_work / "tex"
        textures, tiles_m, models, shared_pbr = _prepare_assets_for_blender(room, base, asset_map, tex_cache_dir, max_tex_px=1024)
        tmp_glb = tmp_work / "scene.glb"
        job = {
            "mode": "export_glb",
            "room": room,
            "textures": textures,
            "material_tiles_m": tiles_m,
            "models": models,
            "shared_pbr": shared_pbr,
            "output_glb": str(tmp_glb),
        }
        job_json = tmp_work / "job.json"
        job_json.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")

        t0 = time.perf_counter()
        proc = subprocess.run(
            [
                blender_exe,
                "--background",
                "--factory-startup",
                "--python-exit-code", "1",
                "--python", str(worker_py),
                "--", str(job_json),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        elapsed = time.perf_counter() - t0
        if proc.returncode != 0 or not tmp_glb.exists():
            tail = (proc.stderr or proc.stdout or "")[-1200:]
            raise RuntimeError(f"Blender GLB export failed (rc={proc.returncode}): {tail}")

        staging = out_path.with_suffix(".tmp.glb")
        shutil.copy2(tmp_glb, staging)
        os.replace(staging, out_path)
    finally:
        shutil.rmtree(tmp_work, ignore_errors=True)

    return {
        "ok": True,
        "cached": False,
        "glb_path": rel_posix(out_path, base),
        "cache_key": cache_key,
        "size_kb": round(out_path.stat().st_size / 1024.0, 1),
        "export_sec": round(elapsed, 2),
    }
