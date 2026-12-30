"""
Generate a privacy-redacted 2D contour overlay directly on top of a calibrated
measurements PDF for geometric verification before 3D approval.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from .paths import ensure_within_root, get_studio_root, project_dir, rel_posix


def _load_font(size: int):
    for candidate in (
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_contour_overlay(
    project_id: str,
    room_id: str = "kitchen_living",
    root: Path | None = None,
) -> dict[str, Any]:
    """
    Overlay the canonical 3D wall/partition/floor-zone/furniture contours directly onto
    the calibrated measurements PDF, strictly redacting title blocks and addresses.
    """
    base = (root or get_studio_root()).resolve()
    pdir = project_dir(project_id, base)
    shell_path = ensure_within_root(pdir / "shared" / "apartment_shell.json", base, allow_missing=False)
    room_path = ensure_within_root(pdir / "rooms" / f"{room_id}.json", base, allow_missing=False)
    shell = json.loads(shell_path.read_text(encoding="utf-8"))
    room = json.loads(room_path.read_text(encoding="utf-8"))

    calib = shell["pdf_calibration"]["obmery"]
    pdf_path = ensure_within_root(pdir / "inputs" / calib["input_file"], base, allow_missing=False)

    scale_pt_per_mm = float(calib["scale_pt_per_mm"])
    ox_pt = float(calib["origin_x_pt"])
    oy_pt = float(calib["origin_y_pt"])

    dpi = 220
    zoom = dpi / 72.0

    doc = pymupdf.open(str(pdf_path))
    page = doc[0]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples).convert("RGBA")
    doc.close()

    # Strictly redact bottom-right Archicad title stamp & footer strip before drawing anything
    mask_draw = ImageDraw.Draw(img)
    mask_draw.rectangle([int(654 * zoom), int(655 * zoom), pix.width, pix.height], fill=(255, 255, 255, 255))
    mask_draw.rectangle([0, int(790 * zoom), pix.width, pix.height], fill=(255, 255, 255, 255))

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    def mm_to_px(x_mm: float, y_mm: float) -> tuple[float, float]:
        x_pt = ox_pt + x_mm * scale_pt_per_mm
        y_pt = oy_pt - y_mm * scale_pt_per_mm
        return (x_pt * zoom, y_pt * zoom)

    # 1. Shade kitchen_living floor zones softly so alignment over measurements is crystal clear
    zone_colors = {
        "zone_wood_living": (210, 140, 60, 52),
        "zone_tile_kitchen_corridor": (45, 130, 185, 48),
    }
    for fz in room["geometry"]["floor_zones"]:
        pts = [mm_to_px(p[0], p[1]) for p in fz["polygon_mm"]]
        fill = zone_colors.get(fz["id"], (100, 180, 100, 45))
        od.polygon(pts, fill=fill, outline=(30, 110, 160, 160))

    # 2. Draw FULL apartment outer shell contour (including 2444 mm chamfered right window wall!) in vivid blue
    outer_poly = [mm_to_px(p[0], p[1]) for p in shell["apartment_inner_contour_mm"]]
    od.line(outer_poly + [outer_poly[0]], fill=(0, 95, 220, 230), width=5)

    # Highlight the 2444 mm chamfered segment explicitly in magenta so reviewer sees it is NOT simplified to a rectangle!
    chamfer = shell.get("chamfer_segment_mm")
    if chamfer:
        p1 = mm_to_px(*chamfer[0])
        p2 = mm_to_px(*chamfer[1])
        od.line([p1, p2], fill=(215, 35, 140, 255), width=7)

    # 3. Draw kitchen_living walls (existing = red, new partitions = emerald green; skip internal backdrop walls)
    for w in room["geometry"]["walls"]:
        if w["id"].endswith("_backdrop"):
            continue
        p1 = mm_to_px(*w["start_mm"])
        p2 = mm_to_px(*w["end_mm"])
        if w["kind"] == "new_partition":
            col = (0, 165, 75, 245)
            width = 7
        else:
            col = (225, 40, 35, 235)
            width = 6
        od.line([p1, p2], fill=col, width=width)

    # 4. Draw openings (doors = amber, windows = cyan, arch = purple)
    walls_by_id = {w["id"]: w for w in room["geometry"]["walls"]}
    for op in room["geometry"]["openings"]:
        w = walls_by_id.get(op["wall_id"])
        if not w:
            continue
        sx, sy = w["start_mm"]
        ex, ey = w["end_mm"]
        dx, dy = ex - sx, ey - sy
        L = max((dx * dx + dy * dy) ** 0.5, 1.0)
        ux, uy = dx / L, dy / L
        o0 = op["offset_from_start_mm"]
        o1 = o0 + op["width_mm"]
        q1 = mm_to_px(sx + ux * o0, sy + uy * o0)
        q2 = mm_to_px(sx + ux * o1, sy + uy * o1)
        color_map = {
            "window": (0, 195, 235, 255),
            "door": (245, 155, 0, 255),
            "arch": (165, 40, 210, 255),
        }
        od.line([q1, q2], fill=color_map.get(op["kind"], (255, 180, 0, 255)), width=9)

    # 5. Draw furniture footprints lightly (dashed-look thin outlines) for verification
    import math
    for obj in room["objects"]:
        if obj["category"] in {"lighting", "wall_decor", "upper_cabinet"}:
            continue
        cx, cy, _ = obj["position_mm"]
        w_mm = obj["dimensions_mm"]["width"]
        d_mm = obj["dimensions_mm"]["depth"]
        yaw = math.radians(obj["rotation_deg"][2])
        c, s = math.cos(yaw), math.sin(yaw)
        corners = []
        for lx, ly in ((-w_mm / 2, -d_mm / 2), (w_mm / 2, -d_mm / 2), (w_mm / 2, d_mm / 2), (-w_mm / 2, d_mm / 2)):
            wx = cx + lx * c - ly * s
            wy = cy + lx * s + ly * c
            corners.append(mm_to_px(wx, wy))
        od.polygon(corners, fill=(255, 255, 255, 65), outline=(45, 45, 45, 210))

    # 6. Draw camera markers (`window`, `entry`) with view cones
    font_sm = _load_font(22)
    font_md = _load_font(28)
    font_lg = _load_font(34)
    for cid, cam in room["cameras"].items():
        cp = mm_to_px(cam["position_mm"][0], cam["position_mm"][1])
        tp = mm_to_px(cam["target_mm"][0], cam["target_mm"][1])
        od.line([cp, tp], fill=(20, 20, 20, 210), width=4)
        r = 12
        od.ellipse([cp[0] - r, cp[1] - r, cp[0] + r, cp[1] + r], fill=(255, 60, 0, 255), outline=(255, 255, 255, 255), width=3)
        od.text((cp[0] + 16, cp[1] - 14), f"CAM: {cid}", fill=(180, 20, 0, 255), font=font_sm)

    combined = Image.alpha_composite(img, overlay).convert("RGB")

    # Crop strictly to floorplan area (ZERO stamps/addresses!) + add clean legend panel on the right
    crop_box = (int(25 * zoom), int(85 * zoom), int(755 * zoom), int(785 * zoom))
    cropped = combined.crop(crop_box)

    legend_w = 880
    canvas = Image.new("RGB", (cropped.width + legend_w, cropped.height), (250, 250, 250))
    canvas.paste(cropped, (0, 0))
    ld = ImageDraw.Draw(canvas)

    import textwrap
    def draw_wrapped(x: int, y: int, text: str, fill, font, width_chars: int = 56, line_h: int = 30) -> int:
        for line in textwrap.wrap(text, width=width_chars):
            ld.text((x, y), line, fill=fill, font=font)
            y += line_h
        return y

    lx = cropped.width + 32
    ly = 36
    ld.text((lx, ly), "Контур 3D поверх обмеров", fill=(20, 20, 25), font=font_lg)
    ly += 52
    ld.text((lx, ly), "Штампы и адрес скрыты локально", fill=(95, 95, 105), font=font_sm)
    ly += 46

    items = [
        ((225, 40, 35), "Существующие стены кухни-гостиной"),
        ((0, 165, 75), "Возводимые перегородки (л. 22)"),
        ((0, 95, 220), "Внутренний контур всей квартиры"),
        ((215, 35, 140), "Скошенный участок 2444 мм (без упрощ.)"),
        ((0, 195, 235), "Оконный проём (2234 мм в нише 2480)"),
        ((245, 155, 0), "Дверные проёмы 800×2300 (от черн. пола)"),
        ((165, 40, 210), "Арочный проём в гардероб 750 мм"),
        ((210, 140, 60), "Зона доски 9,8 м² (Y = 0..2950 мм)"),
        ((45, 130, 185), "Зона плитки кухни и коридора"),
    ]
    for col, label in items:
        ld.rectangle([lx, ly + 4, lx + 34, ly + 24], fill=col)
        ld.text((lx + 46, ly), label, fill=(30, 30, 35), font=font_sm)
        ly += 38

    ly += 20
    ld.text((lx, ly), "Проверка масштаба PDF (3 оси):", fill=(20, 20, 25), font=font_md)
    ly += 40
    checks = [
        f"X: 3450 мм -> {calib['verified_checks']['x_3450_mm']} мм",
        f"Y: 6620 мм -> {calib['verified_checks']['y_6620_mm']} мм",
        f"Диаг.: 2444 мм -> {calib['verified_checks']['diag_2444_mm']} мм",
        "База (0,0): левая стена × линия окна",
    ]
    for ch in checks:
        ld.text((lx + 8, ly), "• " + ch, fill=(45, 45, 55), font=font_sm)
        ly += 34

    ly += 20
    ld.text((lx, ly), "Спорные / неподтвержд. пункты:", fill=(180, 30, 30), font=font_md)
    ly += 40
    for c in room.get("conflicts", [])[:5]:
        ly = draw_wrapped(lx + 8, ly, f"! {c['topic']}", fill=(160, 30, 30), font=font_sm, width_chars=54, line_h=28)
        ly += 8
    unknowns = [d["label"] for d in room.get("dimensions_registry", []) if d["status"] == "unknown"]
    for u in unknowns[:5]:
        ly = draw_wrapped(lx + 8, ly, f"? {u}", fill=(120, 75, 0), font=font_sm, width_chars=54, line_h=28)
        ly += 4

    out_path = pdir / "previews" / f"overlay_{room_id}_obmery.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, optimize=True)
    return {
        "ok": True,
        "overlay_path": rel_posix(out_path, base),
        "size_px": [canvas.width, canvas.height],
        "redacted_stamps": True,
    }
