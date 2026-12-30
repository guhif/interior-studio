"""
Deterministic procedural 3D architectural & multi-slot furniture mesh builders.
All canonical coordinates are integer mm (+Z up, right-handed); meshes are built
directly in meters (mm * 0.001) with exact physical world-space UVs.
"""
from __future__ import annotations

import math
from typing import Any

import mitsuba as mi
import numpy as np


class MeshBuilder:
    """Accumulates triangles with clean per-face flat normals and physical UVs."""

    def __init__(self) -> None:
        self.verts: list[list[float]] = []
        self.uvs: list[list[float]] = []
        self.tris: list[list[int]] = []

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        uv3: tuple[float, float],
    ) -> None:
        base = len(self.verts)
        self.verts.extend([[p0[0], p0[1], p0[2]], [p1[0], p1[1], p1[2]], [p2[0], p2[1], p2[2]], [p3[0], p3[1], p3[2]]])
        self.uvs.extend([[uv0[0], uv0[1]], [uv1[0], uv1[1]], [uv2[0], uv2[1]], [uv3[0], uv3[1]]])
        self.tris.append([base, base + 1, base + 2])
        self.tris.append([base, base + 2, base + 3])

    def add_box(
        self,
        center_m: tuple[float, float, float],
        size_m: tuple[float, float, float],
        rot_z_deg: float = 0.0,
        uv_tile_m: tuple[float, float] = (1.0, 1.0),
    ) -> None:
        cx, cy, cz = center_m
        sx, sy, sz = size_m
        if sx <= 1e-5 or sy <= 1e-5 or sz <= 1e-5:
            return
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        tu = max(uv_tile_m[0], 1e-4)
        tv = max(uv_tile_m[1], 1e-4)
        rad = math.radians(rot_z_deg)
        c, s = math.cos(rad), math.sin(rad)

        def xform(x: float, y: float, z: float) -> tuple[float, float, float]:
            return (x * c - y * s + cx, x * s + y * c + cy, z + cz)

        faces = [
            # Top (+Z)
            ([(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)], sx / tu, sy / tv),
            # Bottom (-Z)
            ([(-hx, hy, -hz), (hx, hy, -hz), (hx, -hy, -hz), (-hx, -hy, -hz)], sx / tu, sy / tv),
            # Front (-Y)
            ([(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)], sx / tu, sz / tv),
            # Back (+Y)
            ([(hx, hy, -hz), (-hx, hy, -hz), (-hx, hy, hz), (hx, hy, hz)], sx / tu, sz / tv),
            # Right (+X)
            ([(hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz), (hx, -hy, hz)], sy / tu, sz / tv),
            # Left (-X)
            ([(-hx, hy, -hz), (-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz)], sy / tu, sz / tv),
        ]
        for corners, umax, vmax in faces:
            pts = [xform(*p) for p in corners]
            self.add_quad(pts[0], pts[1], pts[2], pts[3], (0.0, 0.0), (umax, 0.0), (umax, vmax), (0.0, vmax))

    def add_cylinder(
        self,
        center_bottom_m: tuple[float, float, float],
        r_bottom_m: float,
        r_top_m: float,
        height_m: float,
        segments: int = 16,
    ) -> None:
        cx, cy, cz = center_bottom_m
        for i in range(segments):
            a0 = 2.0 * math.pi * i / segments
            a1 = 2.0 * math.pi * ((i + 1) % segments) / segments
            c0, s0 = math.cos(a0), math.sin(a0)
            c1, s1 = math.cos(a1), math.sin(a1)
            p0 = (cx + r_bottom_m * c0, cy + r_bottom_m * s0, cz)
            p1 = (cx + r_bottom_m * c1, cy + r_bottom_m * s1, cz)
            p2 = (cx + r_top_m * c1, cy + r_top_m * s1, cz + height_m)
            p3 = (cx + r_top_m * c0, cy + r_top_m * s0, cz + height_m)
            u0, u1 = i / segments, (i + 1) / segments
            self.add_quad(p0, p1, p2, p3, (u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0))
        # Top cap
        tc_idx = len(self.verts)
        self.verts.append([cx, cy, cz + height_m])
        self.uvs.append([0.5, 0.5])
        ring_start = len(self.verts)
        for i in range(segments):
            a = 2.0 * math.pi * i / segments
            self.verts.append([cx + r_top_m * math.cos(a), cy + r_top_m * math.sin(a), cz + height_m])
            self.uvs.append([0.5 + 0.5 * math.cos(a), 0.5 + 0.5 * math.sin(a)])
        for i in range(segments):
            self.tris.append([tc_idx, ring_start + i, ring_start + (i + 1) % segments])

    def to_mi_mesh(self, name: str, bsdf_ref: str) -> mi.Mesh:
        mesh = mi.Mesh(
            name,
            vertex_count=len(self.verts),
            face_count=len(self.tris),
            has_vertex_texcoords=True,
            bsdf=mi.load_dict({"type": "diffuse"}) if False else None,
        )
        params = mi.traverse(mesh)
        params["vertex_positions"] = np.array(self.verts, dtype=np.float32).ravel()
        params["vertex_texcoords"] = np.array(self.uvs, dtype=np.float32).ravel()
        params["faces"] = np.array(self.tris, dtype=np.uint32).ravel()
        params.update()
        return mesh

    def to_scene_entry(self, name: str, bsdf_id: str) -> mi.Mesh | None:
        if not self.tris:
            return None
        mesh = mi.Mesh(
            name,
            vertex_count=len(self.verts),
            face_count=len(self.tris),
            has_vertex_texcoords=True,
        )
        params = mi.traverse(mesh)
        params["vertex_positions"] = np.array(self.verts, dtype=np.float32).ravel()
        params["vertex_texcoords"] = np.array(self.uvs, dtype=np.float32).ravel()
        params["faces"] = np.array(self.tris, dtype=np.uint32).ravel()
        params.update()
        return mesh


# ------------------------- Polygon Ear-Clipping -------------------------

def _cross2(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _point_in_tri(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
    c1 = _cross2(a, b, p)
    c2 = _cross2(b, c, p)
    c3 = _cross2(c, a, p)
    return (c1 >= -1e-9 and c2 >= -1e-9 and c3 >= -1e-9) or (c1 <= 1e-9 and c2 <= 1e-9 and c3 <= 1e-9)


def triangulate_polygon_2d(pts: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """Ear-clipping triangulation supporting arbitrary concave simple polygons."""
    n = len(pts)
    if n < 3:
        return []
    # Compute signed area to enforce CCW ordering
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n)) * 0.5
    indices = list(range(n))
    if area < 0:
        indices.reverse()

    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(indices) > 3 and guard < n * n * 2:
        guard += 1
        ear_found = False
        m = len(indices)
        for i in range(m):
            i_prev = indices[(i - 1) % m]
            i_curr = indices[i]
            i_next = indices[(i + 1) % m]
            a, b, c = pts[i_prev], pts[i_curr], pts[i_next]
            if _cross2(a, b, c) <= 1e-9:
                continue
            has_inside = False
            for j in range(m):
                ij = indices[j]
                if ij in (i_prev, i_curr, i_next):
                    continue
                if _point_in_tri(pts[ij], a, b, c):
                    has_inside = True
                    break
            if not has_inside:
                tris.append((i_prev, i_curr, i_next))
                indices.pop(i)
                ear_found = True
                break
        if not ear_found:
            break
    if len(indices) == 3:
        tris.append((indices[0], indices[1], indices[2]))
    return tris


def build_floor_zone_mesh(
    zone: dict[str, Any],
    uv_tile_m: tuple[float, float],
    z_m: float = 0.0,
    flip_normal: bool = False,
) -> MeshBuilder:
    mb = MeshBuilder()
    poly_m = [(p[0] / 1000.0, p[1] / 1000.0) for p in zone["polygon_mm"]]
    tris = triangulate_polygon_2d(poly_m)
    ox = zone["origin_mm"][0] / 1000.0
    oy = zone["origin_mm"][1] / 1000.0
    ang = math.radians(float(zone.get("direction_deg", 0.0)))
    ca, sa = math.cos(ang), math.sin(ang)
    tu = max(uv_tile_m[0], 1e-4)
    tv = max(uv_tile_m[1], 1e-4)

    for px, py in poly_m:
        rx = (px - ox) * ca + (py - oy) * sa
        ry = -(px - ox) * sa + (py - oy) * ca
        mb.verts.append([px, py, z_m])
        mb.uvs.append([rx / tu, ry / tv])

    for i0, i1, i2 in tris:
        if flip_normal:
            mb.tris.append([i0, i2, i1])
        else:
            mb.tris.append([i0, i1, i2])
    return mb


# ------------------------- Walls & Openings -------------------------

def add_wall_geometry(
    wall: dict[str, Any],
    openings: list[dict[str, Any]],
    buckets: dict[str, MeshBuilder],
    mat_tiles: dict[str, tuple[float, float]],
) -> None:
    """Build wall segments around openings, plus baseboards, ceiling cornice, and doors/windows/arches."""
    x1, y1 = wall["start_mm"][0] / 1000.0, wall["start_mm"][1] / 1000.0
    x2, y2 = wall["end_mm"][0] / 1000.0, wall["end_mm"][1] / 1000.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 0.01:
        return
    ux, uy = dx / length, dy / length
    # Outward normal (to the right of start->end when walking CCW around room)
    nx, ny = uy, -ux
    yaw_deg = math.degrees(math.atan2(dy, dx))
    thick = wall["thickness_mm"] / 1000.0
    height = wall["height_mm"] / 1000.0

    mat_wall = wall["finish_interior"]
    tile_w = mat_tiles.get(mat_wall, (1.0, 1.0))
    wb = buckets.setdefault(mat_wall, MeshBuilder())

    def place_local_box(target_mat: str, s0: float, s1: float, z0: float, z1: float, n_off: float, n_thick: float):
        if s1 - s0 <= 1e-4 or z1 - z0 <= 1e-4:
            return
        sm = 0.5 * (s0 + s1)
        zm = 0.5 * (z0 + z1)
        cx = x1 + ux * sm + nx * n_off
        cy = y1 + uy * sm + ny * n_off
        mb = buckets.setdefault(target_mat, MeshBuilder())
        mb.add_box((cx, cy, zm), (s1 - s0, n_thick, z1 - z0), rot_z_deg=yaw_deg, uv_tile_m=mat_tiles.get(target_mat, (1.0, 1.0)))

    # Sort openings along wall
    w_ops = sorted(openings, key=lambda o: o["offset_from_start_mm"])
    cursor = 0.0
    baseboard_mat = wall.get("baseboard_material_id")
    baseboard_h = wall.get("baseboard_height_mm", 60) / 1000.0
    cornice_mat = wall.get("cornice_material_id")
    cornice_h = wall.get("cornice_height_mm", 75) / 1000.0

    # Wall body sits centered at +thick/2 outward from interior line (x1,y1)->(x2,y2)
    wall_n_center = thick * 0.5

    for op in w_ops:
        o0 = max(0.0, op["offset_from_start_mm"] / 1000.0)
        o1 = min(length, o0 + op["width_mm"] / 1000.0)
        sill = op["sill_height_mm"] / 1000.0
        oh = op["height_mm"] / 1000.0
        top = min(height, sill + oh)

        # Solid pier before opening
        if o0 > cursor + 1e-3:
            place_local_box(mat_wall, cursor, o0, 0.0, height, wall_n_center, thick)
            if baseboard_mat and baseboard_h > 0:
                place_local_box(baseboard_mat, cursor, o0, 0.0, baseboard_h, -0.008, 0.016)

        # Below sill (windows)
        if sill > 1e-3:
            place_local_box(mat_wall, o0, o1, 0.0, sill, wall_n_center, thick)
            if baseboard_mat and baseboard_h > 0:
                place_local_box(baseboard_mat, o0, o1, 0.0, baseboard_h, -0.008, 0.016)

        # Header above opening
        if top < height - 1e-3:
            place_local_box(mat_wall, o0, o1, top, height, wall_n_center, thick)

        # Build detailed opening assembly!
        frame_mat = op.get("frame_material_id") or "metal_black"
        panel_mat = op.get("panel_material_id") or "door_white_enamel"

        if op["kind"] == "door":
            # Aurum Doors Palladium style white door + casing + black horizontal groove + black lever handle
            casing_w = 0.065
            place_local_box(panel_mat, o0 - casing_w, o0 + 0.015, 0.0, top + casing_w, -0.012, 0.024)
            place_local_box(panel_mat, o1 - 0.015, o1 + casing_w, 0.0, top + casing_w, -0.012, 0.024)
            place_local_box(panel_mat, o0 - casing_w, o1 + casing_w, top - 0.015, top + casing_w, -0.012, 0.024)
            # Door leaf recessed slightly inside opening
            place_local_box(panel_mat, o0 + 0.018, o1 - 0.018, 0.008, top - 0.018, 0.035, 0.042)
            # Black perimeter shadow reveal + signature horizontal black inlay strip (Aurum Palladium)
            place_local_box(frame_mat, o0 + 0.014, o1 - 0.014, 0.96, 0.978, 0.010, 0.012)
            place_local_box(frame_mat, o0 + 0.014, o0 + 0.022, 0.01, top - 0.015, 0.012, 0.008)
            place_local_box(frame_mat, o1 - 0.022, o1 - 0.014, 0.01, top - 0.015, 0.012, 0.008)
            # Black lever handle
            hx_pos = o0 + 0.095 if "left" in op.get("swing_dir", "inward_left") else o1 - 0.095
            place_local_box(frame_mat, hx_pos - 0.015, hx_pos + 0.015, 0.94, 0.99, -0.015, 0.05)
            place_local_box(frame_mat, hx_pos - 0.01, hx_pos + 0.11, 0.958, 0.974, -0.042, 0.016)

        elif op["kind"] == "window":
            # Deep window sill + 3-section white PVC window frame + mullions + exterior sky backdrop + radiator!
            place_local_box(panel_mat, o0 - 0.04, o1 + 0.04, sill - 0.015, sill + 0.025, wall_n_center - 0.04, thick + 0.08)
            # Outer perimeter frame
            fw = 0.065
            f_n = thick * 0.72
            place_local_box(panel_mat, o0, o0 + fw, sill + 0.025, top, f_n, 0.07)
            place_local_box(panel_mat, o1 - fw, o1, sill + 0.025, top, f_n, 0.07)
            place_local_box(panel_mat, o0, o1, sill + 0.025, sill + 0.025 + fw, f_n, 0.07)
            place_local_box(panel_mat, o0, o1, top - fw, top, f_n, 0.07)
            # 2 vertical mullions (3 realistic apartment window sashes)
            w_span = o1 - o0
            for frac in (1.0 / 3.0, 2.0 / 3.0):
                ms = o0 + w_span * frac
                place_local_box(panel_mat, ms - 0.032, ms + 0.032, sill + 0.025, top, f_n, 0.065)
            # White panel radiator mounted below sill (matching техусловия Элегант 110x250x1700)
            rad_w = min(1.5, w_span * 0.75)
            rc = 0.5 * (o0 + o1)
            place_local_box(panel_mat, rc - rad_w * 0.5, rc + rad_w * 0.5, 0.16, min(sill - 0.12, 0.62), -0.065, 0.095)
            # Soft sheer curtains framing left and right edges of window
            curt_mat = "fabric_curtain_linen"
            for cs0, cs1 in ((o0 - 0.18, o0 + 0.22), (o1 - 0.22, o1 + 0.18)):
                for fold in range(4):
                    ff0 = cs0 + (cs1 - cs0) * (fold / 4.0)
                    ff1 = cs0 + (cs1 - cs0) * ((fold + 0.82) / 4.0)
                    place_local_box(curt_mat, ff0, ff1, 0.03, height - 0.08, -0.09 - (fold % 2) * 0.03, 0.045)

        elif op["kind"] == "arch":
            # Arched top spandrels + draped vertical wardrobe curtains (matching проем в гардероб.jpg!)
            r_arch = (o1 - o0) * 0.5
            spring_z = top - r_arch
            steps = 8
            for k in range(steps):
                a0 = math.pi * (k / steps)
                a1 = math.pi * ((k + 1) / steps)
                am = 0.5 * (a0 + a1)
                sx0 = o0 + r_arch - r_arch * math.cos(a0)
                sx1 = o0 + r_arch - r_arch * math.cos(a1)
                arch_z = spring_z + r_arch * math.sin(am)
                if arch_z < top - 0.005:
                    place_local_box(mat_wall, min(sx0, sx1), max(sx0, sx1), arch_z, top, wall_n_center, thick)
            # Draped linen curtains hanging inside both edges of the wardrobe arch
            curt_mat = op.get("panel_material_id") or "fabric_curtain_linen"
            for side in (0, 1):
                for fold in range(3):
                    if side == 0:
                        fs0 = o0 + 0.015 + fold * 0.055
                        fs1 = fs0 + 0.046
                    else:
                        fs1 = o1 - 0.015 - fold * 0.055
                        fs0 = fs1 - 0.046
                    place_local_box(curt_mat, fs0, fs1, 0.01, spring_z + r_arch * 0.65, wall_n_center - 0.015 + (fold % 2) * 0.025, 0.04)

        cursor = o1

    # Remaining solid wall after last opening
    if cursor < length - 1e-3:
        place_local_box(mat_wall, cursor, length, 0.0, height, wall_n_center, thick)
        if baseboard_mat and baseboard_h > 0:
            place_local_box(baseboard_mat, cursor, length, 0.0, baseboard_h, -0.008, 0.016)

    # Continuous ceiling cornice along full wall length
    if cornice_mat and cornice_h > 0:
        place_local_box(cornice_mat, 0.0, length, height - cornice_h, height, -0.022, 0.044)
        place_local_box(cornice_mat, 0.0, length, height - cornice_h * 0.45, height, -0.040, 0.032)


# ------------------------- Multi-Slot Furniture Builders -------------------------

def add_furniture_object(
    obj: dict[str, Any],
    buckets: dict[str, MeshBuilder],
    mat_tiles: dict[str, tuple[float, float]],
) -> None:
    """Build multi-part procedural furniture mesh where every material slot is cleanly separated."""
    preset = obj["shape_preset"]
    cx, cy, cz = [v / 1000.0 for v in obj["position_mm"]]
    w = obj["dimensions_mm"]["width"] / 1000.0
    d = obj["dimensions_mm"]["depth"] / 1000.0
    h = obj["dimensions_mm"]["height"] / 1000.0
    yaw = float(obj["rotation_deg"][2])
    rad = math.radians(yaw)
    ca, sa = math.cos(rad), math.sin(rad)
    slots = obj["materials"]

    def mat_for(slot_name: str, fallback: str | None = None) -> str:
        if slot_name in slots:
            return slots[slot_name]
        if fallback and fallback in slots:
            return slots[fallback]
        return next(iter(slots.values()))

    def local_box(slot_name: str, lx: float, ly: float, lz_bot: float, sx: float, sy: float, sz: float, fallback: str | None = None):
        mid = mat_for(slot_name, fallback)
        wx = cx + lx * ca - ly * sa
        wy = cy + lx * sa + ly * ca
        wz = cz + lz_bot + sz * 0.5
        mb = buckets.setdefault(mid, MeshBuilder())
        mb.add_box((wx, wy, wz), (sx, sy, sz), rot_z_deg=yaw, uv_tile_m=mat_tiles.get(mid, (1.0, 1.0)))

    def local_cyl(slot_name: str, lx: float, ly: float, lz_bot: float, rb: float, rt: float, ch: float, segs: int = 14, fallback: str | None = None):
        mid = mat_for(slot_name, fallback)
        wx = cx + lx * ca - ly * sa
        wy = cy + lx * sa + ly * ca
        wz = cz + lz_bot
        mb = buckets.setdefault(mid, MeshBuilder())
        mb.add_cylinder((wx, wy, wz), rb, rt, ch, segments=segs)

    # Local convention: width along local X, depth along local Y (front faces -Y, back at +Y)
    if preset == "sofa_modern":
        leg_h = 0.14
        base_h = 0.12
        seat_h = 0.17
        arm_w = 0.12
        back_t = 0.18
        inner_w = max(0.4, w - 2.0 * arm_w)

        # 4 tapered legs
        for sx in (-w * 0.5 + 0.10, w * 0.5 - 0.10):
            for sy in (-d * 0.5 + 0.10, d * 0.5 - 0.10):
                local_cyl("legs", sx, sy, 0.0, 0.018, 0.028, leg_h, 12, fallback="frame")

        # Lower structural deck frame
        local_box("frame", 0.0, 0.0, leg_h, w - 0.02, d - 0.02, base_h, fallback="upholstery")

        # Two plush seat cushions (upholstery slot)
        cw = (inner_w - 0.02) * 0.5
        for side in (-1, 1):
            local_box("upholstery", side * (cw * 0.5 + 0.008), -0.05, leg_h + base_h, cw, d - back_t - 0.02, seat_h)

        # Backrest structural shell + 2 tall plush back cushions
        local_box("upholstery", 0.0, d * 0.5 - back_t * 0.5, leg_h + base_h, w - 0.04, back_t * 0.75, h - leg_h - base_h - 0.06)
        for side in (-1, 1):
            local_box("upholstery", side * (cw * 0.5 + 0.008), d * 0.5 - back_t - 0.04, leg_h + base_h + seat_h - 0.02, cw - 0.02, 0.18, h - leg_h - base_h - seat_h + 0.02)

        # Slim modern armrests
        for side in (-1, 1):
            local_box("upholstery", side * (w * 0.5 - arm_w * 0.5), -0.02, leg_h + base_h, arm_w, d - 0.04, 0.36)

        # 2 accent pillows (separate `pillows` slot so changing upholstery keeps pillows intact!)
        for side in (-1, 1):
            local_box("pillows", side * (inner_w * 0.5 - 0.13), 0.04, leg_h + base_h + seat_h, 0.14, 0.34, 0.32, fallback="upholstery")

    elif preset in ("chair_bar_modern", "chair_dining"):
        seat_z = h * 0.66 if preset == "chair_bar_modern" else 0.45
        seat_t = 0.055
        # 4 slightly inset slim legs
        for sx in (-w * 0.40, w * 0.40):
            for sy in (-d * 0.40, d * 0.40):
                local_cyl("legs", sx, sy, 0.0, 0.014, 0.019, seat_z, 10, fallback="frame")
        # Footrest crossbar ring
        bar_z = seat_z * 0.34
        local_box("frame", 0.0, -d * 0.40, bar_z, w * 0.80, 0.022, 0.022, fallback="legs")
        local_box("frame", 0.0, d * 0.40, bar_z, w * 0.80, 0.022, 0.022, fallback="legs")
        local_box("frame", -w * 0.40, 0.0, bar_z, 0.022, d * 0.80, 0.022, fallback="legs")
        local_box("frame", w * 0.40, 0.0, bar_z, 0.022, d * 0.80, 0.022, fallback="legs")
        # Upholstered seat cushion & curved backrest
        local_box("upholstery", 0.0, 0.0, seat_z, w * 0.90, d * 0.88, seat_t)
        local_box("upholstery", 0.0, d * 0.38, seat_z + seat_t, w * 0.88, 0.065, h - seat_z - seat_t)
        # Short wrap-around side wings on backrest
        for side in (-1, 1):
            local_box("upholstery", side * (w * 0.42), d * 0.14, seat_z + seat_t, 0.055, d * 0.46, (h - seat_z - seat_t) * 0.62)

    elif preset == "chair_desk":
        seat_z = 0.45
        # Central pedestal + 5-star feet
        local_cyl("legs", 0.0, 0.0, 0.06, 0.025, 0.025, seat_z - 0.06, 12, fallback="frame")
        for k in range(5):
            a = math.radians(k * 72)
            local_box("legs", math.cos(a) * 0.16, math.sin(a) * 0.16, 0.04, 0.28, 0.035, 0.03, fallback="frame")
        local_box("upholstery", 0.0, 0.0, seat_z, w * 0.86, d * 0.82, 0.08)
        local_box("upholstery", 0.0, d * 0.36, seat_z + 0.08, w * 0.82, 0.07, h - seat_z - 0.08)
        for side in (-1, 1):
            local_box("frame", side * (w * 0.43), 0.0, seat_z + 0.04, 0.04, d * 0.62, 0.20, fallback="legs")

    elif preset == "desk_modern":
        top_t = 0.038
        local_box("top", 0.0, 0.0, h - top_t, w, d, top_t)
        # Slim black metal sled frame legs on both ends + under-desk drawer
        for side in (-1, 1):
            lx = side * (w * 0.5 - 0.05)
            local_box("legs", lx, -d * 0.5 + 0.05, 0.0, 0.035, 0.035, h - top_t, fallback="frame")
            local_box("legs", lx, d * 0.5 - 0.05, 0.0, 0.035, 0.035, h - top_t, fallback="frame")
            local_box("legs", lx, 0.0, 0.02, 0.035, d - 0.08, 0.03, fallback="frame")
        local_box("frame", 0.0, 0.0, h - top_t - 0.09, w - 0.14, d - 0.12, 0.08, fallback="top")

    elif preset == "tv_console":
        # Exact mid-century oak console matching `тумба под тв.jpg` (tapered oak legs, 3 doors + fluted right door, brass pulls)
        leg_h = 0.18
        body_h = h - leg_h
        for sx in (-w * 0.42, w * 0.42):
            for sy in (-d * 0.36, d * 0.36):
                local_cyl("legs", sx, sy, 0.0, 0.018, 0.028, leg_h, 12, fallback="front")
        # Under-rail stretcher
        local_box("legs", 0.0, 0.0, leg_h - 0.04, w - 0.08, d - 0.06, 0.04, fallback="front")
        # Main carcass & top
        local_box("top", 0.0, 0.0, h - 0.025, w, d, 0.025, fallback="front")
        local_box("front", 0.0, 0.01, leg_h, w - 0.01, d - 0.02, body_h - 0.025)
        # 3 front panel doors with recessed grooves + 1 vertically fluted door on right
        door_w = (w - 0.04) / 4.0
        for idx in range(3):
            dx_c = -w * 0.5 + 0.02 + door_w * (idx + 0.5)
            local_box("front", dx_c, -d * 0.5 + 0.01, leg_h + 0.01, door_w - 0.008, 0.02, body_h - 0.045)
        # Brass handles matching `тумба под тв.jpg`
        for hx in (-w * 0.04, w * 0.04, w * 0.27):
            local_box("hardware", hx, -d * 0.5 - 0.012, leg_h + body_h * 0.48, 0.016, 0.022, 0.055, fallback="legs")
        # Fluted slats on rightmost door
        slat_x0 = w * 0.25
        for s_i in range(9):
            sx_c = slat_x0 + 0.015 + s_i * ((door_w - 0.02) / 9.0)
            local_box("front", sx_c, -d * 0.5 - 0.004, leg_h + 0.01, 0.016, 0.024, body_h - 0.045)

    elif preset == "tv_screen":
        local_box("frame", 0.0, 0.0, 0.0, w, d, h)
        local_box("screen", 0.0, -d * 0.5 - 0.003, 0.018, w - 0.03, 0.006, h - 0.036, fallback="frame")

    elif preset == "kitchen_peninsula":
        # Bar peninsula matching `кухня леруа серая.png`: stone top + matte-black steel outer frame + dark cabinet half
        top_t = 0.042
        local_box("countertop", 0.0, 0.0, h - top_t, w, d, top_t)
        # Black steel bar leg frame on outer end (+X) and front edge
        leg_t = 0.035
        local_box("frame", w * 0.5 - 0.035, -d * 0.5 + 0.035, 0.0, leg_t, leg_t, h - top_t)
        local_box("frame", w * 0.5 - 0.035, d * 0.5 - 0.035, 0.0, leg_t, leg_t, h - top_t)
        local_box("frame", w * 0.5 - 0.035, 0.0, h - top_t - 0.035, leg_t, d - 0.04, leg_t)
        local_box("frame", -w * 0.5 + 0.035, -d * 0.5 + 0.035, 0.0, leg_t, leg_t, h - top_t)
        # Back-side storage cabinet (recessed from south knee-overhang so stools tuck cleanly underneath!)
        local_box("front", -w * 0.06, d * 0.16, 0.10, w * 0.84, d * 0.55, h - top_t - 0.10)
        local_box("frame", -w * 0.06, d * 0.18, 0.0, w * 0.80, d * 0.48, 0.10)

    elif preset == "kitchen_cooktop_run":
        # Base cabinets + built-in oven + induction cooktop + stone backsplash + black cylindrical range hood!
        counter_h = 0.88
        top_t = 0.04
        plinth_h = 0.10
        local_box("frame", 0.0, 0.04, 0.0, w - 0.02, d - 0.08, plinth_h, fallback="front")
        local_box("front", 0.0, 0.0, plinth_h, w, d - 0.02, counter_h - top_t - plinth_h)
        local_box("countertop", 0.0, 0.0, counter_h - top_t, w, d, top_t)
        # Built-in black oven front + glass window + horizontal handle
        local_box("appliances", 0.0, -d * 0.5 - 0.008, plinth_h + 0.14, min(0.59, w * 0.58), 0.02, 0.59, fallback="hardware")
        local_box("hardware", 0.0, -d * 0.5 - 0.028, plinth_h + 0.63, min(0.48, w * 0.46), 0.02, 0.022)
        # Black glass induction cooktop on countertop
        local_box("appliances", 0.0, -0.02, counter_h, min(0.58, w * 0.56), 0.50, 0.012, fallback="hardware")
        # Stone backsplash from counter to upper cabinets (counter_h to counter_h + 0.62)
        local_box("backsplash", 0.0, d * 0.5 - 0.015, counter_h, w, 0.025, 0.65, fallback="countertop")
        # Matte-black cylindrical range hood matching `кухня леруа серая.png` & concept board!
        local_cyl("appliances", 0.0, 0.06, counter_h + 0.66, 0.19, 0.19, max(0.55, h - counter_h - 0.66), 20, fallback="hardware")

    elif preset == "kitchen_sink_run":
        counter_h = 0.88
        top_t = 0.04
        plinth_h = 0.10
        local_box("frame", 0.0, 0.04, 0.0, w - 0.02, d - 0.08, plinth_h, fallback="front")
        # Segmented base cabinet doors
        n_doors = max(2, int(round(w / 0.50)))
        dw = (w - 0.02) / n_doors
        for i in range(n_doors):
            dx_c = -w * 0.5 + 0.01 + dw * (i + 0.5)
            local_box("front", dx_c, 0.0, plinth_h, dw - 0.006, d - 0.02, counter_h - top_t - plinth_h)
            local_box("hardware", dx_c, -d * 0.5 - 0.012, counter_h - top_t - 0.08, 0.14, 0.018, 0.016)
        local_box("countertop", 0.0, 0.0, counter_h - top_t, w, d, top_t)
        # Sink bowl + matte-black gooseneck faucet
        local_box("hardware", -w * 0.15, -0.02, counter_h - 0.005, 0.52, 0.42, 0.018)
        local_cyl("hardware", -w * 0.15, 0.19, counter_h, 0.016, 0.014, 0.30, 10)
        local_box("hardware", -w * 0.15, 0.10, counter_h + 0.28, 0.024, 0.18, 0.022)
        # Stone backsplash
        local_box("backsplash", 0.0, d * 0.5 - 0.015, counter_h, w, 0.025, 0.65, fallback="countertop")
        # Upper cabinets (white & natural oak matching concept board!)
        upper_z = counter_h + 0.65
        upper_h = max(0.70, h - upper_z)
        upper_d = 0.35
        for i in range(n_doors):
            dx_c = -w * 0.5 + 0.01 + dw * (i + 0.5)
            u_slot = "upper_oak" if (i == 0 and "upper_oak" in slots) else "upper_front"
            local_box(u_slot, dx_c, d * 0.5 - upper_d * 0.5, upper_z, dw - 0.006, upper_d, upper_h, fallback="front")

    elif preset == "fridge_tall":
        plinth_h = 0.08
        local_box("frame", 0.0, 0.03, 0.0, w - 0.02, d - 0.06, plinth_h, fallback="front")
        # Lower freezer & upper fridge split doors
        local_box("front", 0.0, 0.0, plinth_h, w - 0.01, d - 0.01, 0.72)
        local_box("front", 0.0, 0.0, plinth_h + 0.73, w - 0.01, d - 0.01, h - plinth_h - 0.73)
        # Sleek vertical handles
        local_box("hardware", -w * 0.40, -d * 0.5 - 0.018, plinth_h + 0.42, 0.018, 0.026, 0.26)
        local_box("hardware", -w * 0.40, -d * 0.5 - 0.018, plinth_h + 0.85, 0.018, 0.026, 0.34)

    elif preset == "pendant_light":
        # Ceiling canopy + thin stem + black modern cone/ring shade
        local_cyl("frame", 0.0, 0.0, h - 0.04, 0.055, 0.055, 0.04, 14)
        local_cyl("frame", 0.0, 0.0, 0.24, 0.006, 0.006, max(0.10, h - 0.28), 8)
        local_cyl("shade", 0.0, 0.0, 0.0, w * 0.5, w * 0.16, 0.26, 20, fallback="frame")

    else:
        # Generic parametric bounding box proxy
        local_box(next(iter(slots.keys())), 0.0, 0.0, 0.0, w, d, h)
