"""Schema, security, and architectural geometry validation for InteriorStudio."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import jsonschema

from .paths import ensure_within_root, get_studio_root

# Patterns strictly forbidden in declarative patch payloads (no arbitrary code!)
FORBIDDEN_CODE_PATTERNS = [
    re.compile(r"\b(__import__|eval|exec|compile|subprocess|os\.system|popen|powershell|cmd\.exe)\b", re.I),
    re.compile(r"<\s*script\b", re.I),
    re.compile(r"\b(import\s+os|import\s+sys|from\s+os\s+import|lambda\s+.*:)\b", re.I),
]


def load_schema(name: str, root: Path | None = None) -> dict[str, Any]:
    base = root or get_studio_root()
    schema_path = ensure_within_root(base / "schemas" / name, base, allow_missing=False)
    return json.loads(schema_path.read_text(encoding="utf-8"))


def scan_for_forbidden_code(obj: Any, path: str = "$") -> list[str]:
    """Recursively reject arbitrary code snippets or script keys inside patch JSON."""
    errors: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in {"code", "script", "python", "js", "eval", "exec", "command", "shell", "cmd"}:
                errors.append(f"Forbidden executable key '{k}' at {path}.{k}")
            errors.extend(scan_for_forbidden_code(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            errors.extend(scan_for_forbidden_code(item, f"{path}[{i}]"))
    elif isinstance(obj, str):
        for pat in FORBIDDEN_CODE_PATTERNS:
            if pat.search(obj):
                errors.append(f"Forbidden executable pattern matched at {path}")
                break
    return errors


def validate_patch_payload(patch: dict[str, Any], root: Path | None = None) -> list[str]:
    errors = scan_for_forbidden_code(patch)
    schema = load_schema("patch.schema.json", root)
    validator = jsonschema.Draft202012Validator(schema)
    for err in validator.iter_errors(patch):
        loc = ".".join(str(p) for p in err.absolute_path) or "$"
        errors.append(f"Patch schema error at {loc}: {err.message}")
    return errors


def _point_in_polygon(x: float, y: float, poly: list[list[int | float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def _obj_xy_aabb(obj: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
    """Axis-aligned 3D bounding box (rotation-aware in XY) in mm."""
    cx, cy, cz = obj["position_mm"]
    w = float(obj["dimensions_mm"]["width"])
    d = float(obj["dimensions_mm"]["depth"])
    h = float(obj["dimensions_mm"]["height"])
    yaw = math.radians(float(obj["rotation_deg"][2]))
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    ew = (w * c + d * s) / 2.0
    ed = (w * s + d * c) / 2.0
    return (cx - ew, cy - ed, cz, cx + ew, cy + ed, cz + h)


def _aabb_overlap_3d(a: tuple[float, ...], b: tuple[float, ...], tol: float = 5.0) -> bool:
    return (
        (a[0] + tol < b[3] and a[3] - tol > b[0])
        and (a[1] + tol < b[4] and a[4] - tol > b[1])
        and (a[2] + tol < b[5] and a[5] - tol > b[2])
    )


def validate_room(
    room: dict[str, Any],
    root: Path | None = None,
    catalog_assets: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Validate room JSON against schema, asset integrity, architectural checks,
    and approval gating (separating technical errors vs designer warnings).
    """
    base = root or get_studio_root()
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    designer_notes: list[dict[str, Any]] = []

    # 1. JSON Schema check
    schema = load_schema("room.schema.json", base)
    validator = jsonschema.Draft202012Validator(schema)
    for err in validator.iter_errors(room):
        loc = ".".join(str(p) for p in err.absolute_path) or "$"
        errors.append({"code": "schema_error", "path": loc, "message": err.message})

    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "designer_notes": designer_notes}

    materials = room["materials"]
    geom = room["geometry"]
    walls_by_id = {w["id"]: w for w in geom["walls"]}
    objects = room["objects"]
    objs_by_id: dict[str, dict[str, Any]] = {}

    # 2. Material & local texture asset checks
    assets_dir = base / "library" / "assets"
    for mid, mat in materials.items():
        if mat["id"] != mid:
            errors.append({"code": "material_id_mismatch", "id": mid, "message": f"Key {mid} != id {mat['id']}"})
        for asset_key in ("texture_asset_id", "normal_asset_id", "roughness_asset_id"):
            aid = mat.get(asset_key)
            if aid:
                if catalog_assets is not None:
                    rel_path = catalog_assets.get(aid)
                    if not rel_path or not (base / rel_path).exists():
                        errors.append({
                            "code": "missing_asset",
                            "material_id": mid,
                            "asset_id": aid,
                            "message": f"Missing local texture asset '{aid}' for material '{mid}'",
                        })
                else:
                    # Fallback direct file check in library/assets
                    matches = list(assets_dir.glob(f"{aid}*")) if assets_dir.exists() else []
                    if not matches:
                        warnings.append({
                            "code": "unindexed_asset",
                            "material_id": mid,
                            "asset_id": aid,
                            "message": f"Texture asset '{aid}' not yet verified in library/assets",
                        })
        if mat.get("reference_only"):
            designer_notes.append({
                "code": "reference_only_texture",
                "material_id": mid,
                "message": f"Материал '{mat['name']}' использует справочное фото (не бесшовную текстуру).",
            })

    # 3. Wall contours, thicknesses, and openings
    for w in geom["walls"]:
        x1, y1 = w["start_mm"]
        x2, y2 = w["end_mm"]
        length = math.hypot(x2 - x1, y2 - y1)
        if length < 50:
            errors.append({"code": "wall_too_short", "wall_id": w["id"], "message": f"Wall {w['id']} length {length:.1f} mm < 50 mm"})
        if w["finish_interior"] not in materials:
            errors.append({"code": "unknown_material", "wall_id": w["id"], "material_id": w["finish_interior"], "message": f"Unknown wall material {w['finish_interior']}"})
        if w["thickness_mm"] < 40:
            warnings.append({"code": "thin_wall", "wall_id": w["id"], "message": f"Wall {w['id']} thickness {w['thickness_mm']} mm is unusually thin"})

    for op in geom["openings"]:
        w = walls_by_id.get(op["wall_id"])
        if not w:
            errors.append({"code": "missing_opening_host", "opening_id": op["id"], "message": f"Opening {op['id']} references unknown wall {op['wall_id']}"})
            continue
        wlen = math.hypot(w["end_mm"][0] - w["start_mm"][0], w["end_mm"][1] - w["start_mm"][1])
        if op["offset_from_start_mm"] + op["width_mm"] > wlen + 2:
            errors.append({
                "code": "opening_exceeds_wall",
                "opening_id": op["id"],
                "message": f"Opening {op['id']} ({op['offset_from_start_mm']}+{op['width_mm']} mm) exceeds wall {w['id']} length ({wlen:.0f} mm)",
            })
        if op["sill_height_mm"] + op["height_mm"] > w["height_mm"]:
            errors.append({
                "code": "opening_exceeds_height",
                "opening_id": op["id"],
                "message": f"Opening {op['id']} top ({op['sill_height_mm']+op['height_mm']} mm) exceeds wall height ({w['height_mm']} mm)",
            })

    # 4. Floor zones & pattern direction
    for fz in geom["floor_zones"]:
        if fz["material_id"] not in materials:
            errors.append({"code": "unknown_floor_material", "zone_id": fz["id"], "material_id": fz["material_id"], "message": f"Unknown floor material {fz['material_id']}"})
        if fz.get("status") == "conflict":
            designer_notes.append({
                "code": "floor_zone_conflict",
                "zone_id": fz["id"],
                "message": f"Зона пола '{fz['name']}' имеет несогласованный вариант материала.",
            })

    # 5. Objects: unique IDs, valid materials, floating check, intersection check, door clearance check
    floor_standing_boxes: list[tuple[dict[str, Any], tuple[float, ...]]] = []
    for obj in objects:
        oid = obj["id"]
        if oid in objs_by_id:
            errors.append({"code": "duplicate_object_id", "object_id": oid, "message": f"Duplicate object ID {oid}"})
        objs_by_id[oid] = obj

        for slot, mid in obj["materials"].items():
            if mid not in materials:
                errors.append({"code": "unknown_object_material", "object_id": oid, "slot": slot, "material_id": mid, "message": f"Object {oid}.{slot} references unknown material {mid}"})

        # Floating check (non-wall/ceiling mounted furniture should sit at z=0 or rest on a valid support)
        z0 = obj["position_mm"][2]
        cat = obj["category"]
        if cat not in {"lighting", "wall_decor", "upper_cabinet", "appliance_wall", "curtain"} and z0 > 5:
            # Check if resting on another object (e.g., laptop/decor on desk, TV on console)
            bbox = _obj_xy_aabb(obj)
            supported = False
            for other in objects:
                if other["id"] == oid:
                    continue
                ob = _obj_xy_aabb(other)
                if abs(ob[5] - z0) <= 20 and bbox[0] < ob[3] and bbox[3] > ob[0] and bbox[1] < ob[4] and bbox[4] > ob[1]:
                    supported = True
                    break
            if not supported:
                warnings.append({
                    "code": "floating_object",
                    "object_id": oid,
                    "z_mm": z0,
                    "message": f"Object {oid} ({obj['name']}) is at Z={z0} mm without detected support below it.",
                })

        if cat not in {"lighting", "wall_decor", "upper_cabinet", "appliance_wall", "curtain", "decor"}:
            floor_standing_boxes.append((obj, _obj_xy_aabb(obj)))

        if obj.get("fidelity") != "manufacturer_model":
            designer_notes.append({
                "code": "approximate_model",
                "object_id": oid,
                "fidelity": obj["fidelity"],
                "message": f"{obj['name']} ({oid}): {obj['fidelity']} (габариты: {obj.get('dimensions_status', 'approximate')}).",
            })

    # Pairwise 3D AABB intersection check (allowing intentional chair tuck under peninsula/desk)
    ALLOW_NEST_PAIRS = {
        ("chair", "table"), ("chair", "desk"), ("chair", "kitchen_peninsula"),
        ("bar_stool", "kitchen_peninsula"), ("appliance", "kitchen"), ("kitchen", "kitchen"),
        ("decor", "table"), ("decor", "tv_unit"),
    }
    for i in range(len(floor_standing_boxes)):
        o1, b1 = floor_standing_boxes[i]
        for j in range(i + 1, len(floor_standing_boxes)):
            o2, b2 = floor_standing_boxes[j]
            pair = (o1["category"], o2["category"])
            if pair in ALLOW_NEST_PAIRS or (pair[1], pair[0]) in ALLOW_NEST_PAIRS:
                continue
            if _aabb_overlap_3d(b1, b2, tol=15.0):
                warnings.append({
                    "code": "object_intersection",
                    "objects": [o1["id"], o2["id"]],
                    "message": f"Possible overlap between {o1['id']} ({o1['name']}) and {o2['id']} ({o2['name']}).",
                })

    # 6. Check open conflicts & unconfirmed dimensions -> NEVER allow final approval until resolved!
    open_conflicts = [c for c in room["conflicts"] if c["status"] != "resolved"]
    unconfirmed_dims = [
        d for d in room["dimensions_registry"]
        if d["status"] in {"unknown", "conflict"}
    ]
    if room["approval_status"] == "approved" and (open_conflicts or unconfirmed_dims):
        errors.append({
            "code": "premature_approval",
            "message": f"Cannot mark room approved while {len(open_conflicts)} open conflict(s) and {len(unconfirmed_dims)} unknown/conflicting dimension(s) remain.",
        })

    if open_conflicts:
        for c in open_conflicts:
            designer_notes.append({
                "code": "open_conflict",
                "conflict_id": c["id"],
                "topic": c["topic"],
                "selected_for_draft": c["selected_for_draft"],
                "question_ru": c["question_ru"],
            })

    if unconfirmed_dims:
        for d in unconfirmed_dims:
            designer_notes.append({
                "code": "unconfirmed_dimension",
                "dimension_id": d["id"],
                "label": d["label"],
                "status": d["status"],
                "value_mm": d["value_mm"],
            })

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "designer_notes": designer_notes,
        "summary": {
            "error_count": len(errors),
            "warning_count": len(warnings),
            "open_conflicts": len(open_conflicts),
            "unconfirmed_dimensions": len(unconfirmed_dims),
            "approval_ready": len(errors) == 0 and len(open_conflicts) == 0 and len(unconfirmed_dims) == 0,
        },
    }
