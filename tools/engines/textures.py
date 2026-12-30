"""
Unicode-safe local texture loader and physically-scaled procedural texture generators
for Mitsuba 3 CPU rendering (works cleanly with Cyrillic paths & zero cloud deps).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import mitsuba as mi
import numpy as np
from PIL import Image, ImageDraw


def hex_to_rgb01(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def srgb_to_linear(arr: np.ndarray) -> np.ndarray:
    return np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4).astype(np.float32)


def array_srgb_to_mi_bitmap(arr_u8: np.ndarray) -> mi.Bitmap:
    arr = np.asarray(arr_u8, dtype=np.float32) / 255.0
    lin = srgb_to_linear(arr)
    return mi.Bitmap(lin, mi.Bitmap.PixelFormat.RGB)


def load_image_bitmap(image_path: Path) -> mi.Bitmap:
    """Load any Unicode/Cyrillic image file via Pillow into a linear float32 Mitsuba Bitmap."""
    im = Image.open(image_path).convert("RGB")
    return array_srgb_to_mi_bitmap(np.asarray(im, dtype=np.uint8))


def generate_octagon_tile_bitmap(
    base_hex: str = "#EAE7E0",
    insert_hex: str = "#222428",
    grout_hex: str = "#C4C0B8",
    tile_mm: float = 200.0,
    insert_mm: float = 46.0,
    grout_mm: float = 2.0,
    res: int = 512,
) -> mi.Bitmap:
    """
    Generate a seamless tileable Equipe Octagon 200x200 Blanco Mate + 46x46 Taco Negro Mate
    porcelain texture at exact physical proportions (1 tile = tile_mm x tile_mm).
    """
    rng = np.random.default_rng(20547)
    base_rgb = np.array([int(base_hex[i:i+2], 16) for i in (1, 3, 5)], dtype=np.float32)
    ins_rgb = np.array([int(insert_hex[i:i+2], 16) for i in (1, 3, 5)], dtype=np.float32)
    grout_rgb = np.array([int(grout_hex[i:i+2], 16) for i in (1, 3, 5)], dtype=np.float32)

    # Coordinate grid in mm over [0, tile_mm)
    coords = (np.arange(res, dtype=np.float32) + 0.5) * (tile_mm / res)
    xx, yy = np.meshgrid(coords, coords)

    # Distance to nearest grid edge (for grout lines)
    dx_edge = np.minimum(xx, tile_mm - xx)
    dy_edge = np.minimum(yy, tile_mm - yy)

    # Distance to nearest corner in L1 norm (diamond/taco insert rotated 45 deg at corners)
    # A 46x46 square rotated 45 deg has half-diagonal = insert_mm / sqrt(2)
    half_diag = insert_mm / math.sqrt(2.0)
    corner_l1 = dx_edge + dy_edge

    # Subtle natural matte ceramic micro-variation
    noise = rng.normal(0.0, 2.2, size=(res, res, 1)).astype(np.float32)
    img = np.broadcast_to(base_rgb, (res, res, 3)).astype(np.float32) + noise

    # Grout along square borders & around the corner diamond
    g_half = max(grout_mm * 0.5, 0.8)
    grout_mask = (dx_edge < g_half) | (dy_edge < g_half) | (np.abs(corner_l1 - half_diag) < grout_mm * 0.75)
    insert_mask = corner_l1 < (half_diag - grout_mm * 0.55)

    img[grout_mask] = grout_rgb + noise[grout_mask] * 0.4
    img[insert_mask] = ins_rgb + noise[insert_mask] * 0.5

    u8 = np.clip(img, 0, 255).astype(np.uint8)
    return array_srgb_to_mi_bitmap(u8)


def generate_wood_planks_bitmap(
    base_hex: str = "#9B7E62",
    plank_width_mm: float = 150.0,
    planks_across: int = 6,
    res: int = 512,
) -> tuple[mi.Bitmap, tuple[float, float]]:
    """
    Generate a seamless engineered oak plank floor texture (e.g., Parketoff Goodwin 150mm)
    returning (mi.Bitmap, physical_size_mm=(width_mm, length_mm)).
    """
    rng = np.random.default_rng(15014)
    base_rgb = np.array([int(base_hex[i:i+2], 16) for i in (1, 3, 5)], dtype=np.float32)
    tile_w_mm = plank_width_mm * planks_across
    tile_l_mm = 1200.0  # typical plank length repeat

    img = np.zeros((res, res, 3), dtype=np.float32)
    px_per_plank = res / planks_across

    for p in range(planks_across):
        x0 = int(round(p * px_per_plank))
        x1 = int(round((p + 1) * px_per_plank))
        w = max(1, x1 - x0)
        # Split each plank column into 2 staggered boards vertically
        joint_y = int(((p * 0.37 + 0.21) % 1.0) * res)
        for seg_idx, (y0, y1) in enumerate([(0, joint_y), (joint_y, res)]):
            if y1 <= y0:
                continue
            tone = rng.uniform(-14.0, 14.0)
            warm = np.array([tone * 1.1, tone * 0.95, tone * 0.75], dtype=np.float32)
            # Fine wood grain streaks along Y
            x_coords = np.linspace(0, 1, w, dtype=np.float32)[None, :]
            y_coords = np.linspace(0, 1, y1 - y0, dtype=np.float32)[:, None]
            freq = rng.uniform(10.0, 22.0)
            phase = rng.uniform(0.0, 6.28)
            grain = (
                np.sin(x_coords * freq + np.sin(y_coords * 6.0 + phase) * 0.7) * 5.5
                + rng.normal(0.0, 2.0, size=(y1 - y0, w)).astype(np.float32)
            )
            block = base_rgb[None, None, :] + warm[None, None, :] + grain[:, :, None]
            img[y0:y1, x0:x1, :] = block

        # Micro-bevel seam between planks
        img[:, x0 : min(x0 + 2, res), :] *= 0.72
        img[max(0, joint_y - 1) : min(res, joint_y + 1), x0:x1, :] *= 0.74

    u8 = np.clip(img, 0, 255).astype(np.uint8)
    return array_srgb_to_mi_bitmap(u8), (tile_w_mm, tile_l_mm)


def generate_fabric_bitmap(base_hex: str, res: int = 256) -> mi.Bitmap:
    """Generate subtle woven upholstery fabric micro-texture."""
    rng = np.random.default_rng(abs(hash(base_hex)) % (2**31))
    base_rgb = np.array([int(base_hex[i:i+2], 16) for i in (1, 3, 5)], dtype=np.float32)
    yy, xx = np.mgrid[0:res, 0:res]
    weave = (
        np.sin(xx * 0.9) * 3.2
        + np.sin(yy * 0.9) * 3.2
        + ((xx + yy) % 2 - 0.5) * 3.0
        + rng.normal(0.0, 2.8, size=(res, res))
    ).astype(np.float32)
    img = np.clip(base_rgb[None, None, :] + weave[:, :, None], 0, 255).astype(np.uint8)
    return array_srgb_to_mi_bitmap(img)


def generate_marble_bitmap(base_hex: str = "#DBD8D2", res: int = 384) -> mi.Bitmap:
    """Generate soft light-grey veined stone/marble backsplash & countertop texture."""
    rng = np.random.default_rng(7711)
    base_rgb = np.array([int(base_hex[i:i+2], 16) for i in (1, 3, 5)], dtype=np.float32)
    yy, xx = np.mgrid[0:res, 0:res].astype(np.float32) / res
    turb = np.sin(xx * 10.0 + yy * 7.0 + np.sin(xx * 18.0 - yy * 14.0) * 0.9)
    vein = np.exp(-((turb) ** 2) * 18.0) * -22.0
    mottle = np.sin(xx * 5.0 - yy * 4.0) * 6.0 + rng.normal(0.0, 2.0, size=(res, res))
    img = np.clip(base_rgb[None, None, :] + (vein + mottle)[:, :, None], 0, 255).astype(np.uint8)
    return array_srgb_to_mi_bitmap(img)


def build_mitsuba_bsdf(
    mat: dict[str, Any],
    studio_root: Path,
    asset_map: dict[str, str],
) -> tuple[dict[str, Any], tuple[float, float]]:
    """
    Build a Mitsuba 3 `principled` BSDF dictionary from a canonical Material spec,
    returning (bsdf_dict, physical_tile_size_m=(u_m, v_m)).
    """
    kind = mat["kind"]
    roughness = float(mat.get("roughness", 0.6))
    metallic = float(mat.get("metallic", 0.0))
    base_hex = mat["base_color_hex"]
    r, g, b = hex_to_rgb01(base_hex)
    lin_rgb = [float(v) for v in srgb_to_linear(np.array([r, g, b], dtype=np.float32))]

    phys_mm = mat.get("physical_size_mm") or [1000.0, 1000.0]
    phys_m = (float(phys_mm[0]) / 1000.0, float(phys_mm[1]) / 1000.0)

    # Check if material has a real local non-reference-only image texture
    tex_aid = mat.get("texture_asset_id")
    use_image = bool(tex_aid and not mat.get("reference_only", False) and tex_aid in asset_map)

    base_color_plugin: dict[str, Any]
    if kind == "glass":
        return (
            {
                "type": "dielectric",
                "int_ior": 1.5,
                "ext_ior": 1.0,
            },
            phys_m,
        )

    if use_image:
        img_path = studio_root / asset_map[tex_aid]
        if img_path.exists():
            bmp = load_image_bitmap(img_path)
            base_color_plugin = {
                "type": "bitmap",
                "bitmap": bmp,
                "raw": True,
                "wrap_mode": "repeat",
            }
        else:
            base_color_plugin = {"type": "rgb", "value": lin_rgb}
    elif kind == "tile_octagon":
        tile_mm = float(mat.get("tile_size_mm", 200.0))
        ins_mm = float(mat.get("insert_size_mm", 46.0))
        grout_mm = float(mat.get("grout_width_mm", 2.0))
        bmp = generate_octagon_tile_bitmap(
            base_hex=base_hex,
            insert_hex=mat.get("accent_color_hex", "#222428"),
            grout_hex=mat.get("grout_color_hex", "#C4C0B8"),
            tile_mm=tile_mm,
            insert_mm=ins_mm,
            grout_mm=grout_mm,
        )
        phys_m = (tile_mm / 1000.0, tile_mm / 1000.0)
        base_color_plugin = {"type": "bitmap", "bitmap": bmp, "raw": True, "wrap_mode": "repeat"}
    elif kind == "wood_plank":
        pw = float(mat.get("plank_width_mm", 150.0))
        bmp, size_mm = generate_wood_planks_bitmap(base_hex=base_hex, plank_width_mm=pw)
        phys_m = (size_mm[0] / 1000.0, size_mm[1] / 1000.0)
        base_color_plugin = {"type": "bitmap", "bitmap": bmp, "raw": True, "wrap_mode": "repeat"}
    elif kind == "fabric":
        bmp = generate_fabric_bitmap(base_hex)
        phys_m = (0.35, 0.35)
        base_color_plugin = {"type": "bitmap", "bitmap": bmp, "raw": True, "wrap_mode": "repeat"}
    elif kind == "stone":
        bmp = generate_marble_bitmap(base_hex)
        phys_m = (0.9, 0.9)
        base_color_plugin = {"type": "bitmap", "bitmap": bmp, "raw": True, "wrap_mode": "repeat"}
    else:
        base_color_plugin = {"type": "rgb", "value": lin_rgb}

    bsdf: dict[str, Any] = {
        "type": "principled",
        "base_color": base_color_plugin,
        "roughness": max(0.05, min(1.0, roughness)),
        "metallic": max(0.0, min(1.0, metallic)),
    }
    if kind == "fabric":
        bsdf["sheen"] = 0.25
        bsdf["specular"] = 0.15
    elif kind in {"wood_plank", "matte_laminate"}:
        bsdf["specular"] = 0.45
    return bsdf, phys_m
