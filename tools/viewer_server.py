"""
Local 100% offline HTTP server & state bridge for the designer-friendly 3D walkthrough viewer.

Read-only with respect to canonical room JSON (`rooms/<room>.json` is NEVER edited here!).
Writes ONLY to `projects/<id>/state/`:
  - `selection.json` + `selection_view.png`  ("Умная записка" -> `interior selection`)
  - `custom_cameras.json`                    ("Сохранить этот ракурс" -> `interior preview --camera <id>`)
"""
from __future__ import annotations

import base64
import datetime
import json
import mimetypes
import re
import socket
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .core.paths import ensure_within_root, get_studio_root, project_dir, rel_posix
from .core.storage import (
    atomic_write_bytes,
    atomic_write_json,
    draft_file_path,
    get_studio_config,
    load_project_state,
    load_room,
    sha256_json,
)
from .engines import blender_engine

SLOT_LABELS_RU: dict[str, str] = {
    "upholstery": "Обивка",
    "pillows": "Подушки",
    "legs": "Ножки",
    "frame": "Каркас / основание",
    "top": "Столешница",
    "front": "Фасады",
    "upper_front": "Верхние шкафы",
    "upper_oak": "Деревянный верхний шкаф",
    "countertop": "Столешница",
    "backsplash": "Фартук",
    "hardware": "Фурнитура / мойка / кран",
    "appliances": "Техника",
    "shade": "Плафон",
    "screen": "Экран",
    "finish_interior": "Отделка стены",
    "baseboard_material_id": "Плинтус",
    "cornice_material_id": "Потолочный карниз",
    "material_id": "Покрытие пола",
    "panel_material_id": "Полотно / шторы",
    "frame_material_id": "Наличники / рама / ручка",
    "curtains": "Шторы",
    "radiator": "Радиатор",
    "glass": "Стекло",
    "ceiling_material_id": "Потолок",
    "whole": "Весь предмет целиком",
    "glass_blocks": "Стеклоблоки с подсветкой",
    "lightbox": "Световое панно / логотип",
    "backdrop": "Фотофон / циклорама",
    "roll_accent": "Запасной цветной фон",
    "panel": "Панель отражателя",
    "curtain": "Штора фотозоны",
    "shelves": "Полки и задняя панель",
    "cups": "Посуда и декор",
    "espresso": "Кофемашина и техника",
    "trays": "Ванночки проявки",
    "enlarger": "Фотоувеличитель",
    "pot": "Кашпо",
    "plant": "Растение",
    "artwork": "Постер / фотопанно",
    "slats": "Реечный потолок",
}

ACTION_HINTS_RU: dict[str, str] = {
    "change_material": "Поменять цвет / материал",
    "move_rotate": "Подвинуть или повернуть",
    "resize": "Изменить размер",
    "replace_model": "Заменить модель",
    "question": "Просто спросить / уточнить",
}

CAMERA_LABELS_RU: dict[str, str] = {
    "window": "От окна",
    "entry": "От входа",
    "living_corner": "Угол дивана",
    "corridor": "Коридор и двери",
    "reception": "Вход и ресепшн",
    "coworking_coffee": "Коворкинг и кофейная",
    "photo_studio": "Зона фотосъёмки",
    "print_zone": "Зона печати",
    "darkroom": "Проявочная",
}


# ------------------------- State Helpers (Selection & Custom Cameras) -------------------------

def selection_file_path(project_id: str, root: Path | None = None) -> Path:
    return project_dir(project_id, root) / "state" / "selection.json"


def selection_screenshot_path(project_id: str, root: Path | None = None) -> Path:
    return project_dir(project_id, root) / "state" / "selection_view.png"


def custom_cameras_path(project_id: str, root: Path | None = None) -> Path:
    return project_dir(project_id, root) / "state" / "custom_cameras.json"


def load_selection(project_id: str, root: Path | None = None) -> dict[str, Any] | None:
    p = selection_file_path(project_id, root)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def clear_selection(project_id: str, root: Path | None = None) -> bool:
    p = selection_file_path(project_id, root)
    img = selection_screenshot_path(project_id, root)
    existed = p.exists() or img.exists()
    p.unlink(missing_ok=True)
    img.unlink(missing_ok=True)
    return existed


def load_custom_cameras(project_id: str, room_id: str, root: Path | None = None) -> dict[str, dict[str, Any]]:
    p = custom_cameras_path(project_id, root)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        cams = data.get(room_id, {})
        return cams if isinstance(cams, dict) else {}
    except Exception:
        return {}


def save_custom_camera(
    project_id: str,
    room_id: str,
    position_mm: list[int],
    target_mm: list[int],
    fov_deg: float = 62.0,
    label_ru: str = "",
    root: Path | None = None,
) -> dict[str, Any]:
    base = (root or get_studio_root()).resolve()
    p = custom_cameras_path(project_id, base)
    all_cams: dict[str, Any] = {}
    if p.exists():
        try:
            all_cams = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            all_cams = {}

    room_cams: dict[str, Any] = all_cams.setdefault(room_id, {})
    idx = 1
    while f"custom_view_{idx}" in room_cams:
        idx += 1
    cam_id = f"custom_view_{idx}"
    clean_label = (label_ru or "").strip()[:64] or f"Мой ракурс {idx}"

    cam_spec = {
        "id": cam_id,
        "name": clean_label,
        "position_mm": [int(round(v)) for v in position_mm[:3]],
        "target_mm": [int(round(v)) for v in target_mm[:3]],
        "fov_deg": round(max(30.0, min(95.0, float(fov_deg))), 1),
        "resolution": [1280, 854],
        "exposure": 1.0,
        "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "3d_viewer",
    }
    room_cams[cam_id] = cam_spec
    atomic_write_json(p, all_cams)
    return cam_spec


def resolve_camera_into_room(
    project_id: str,
    room: dict[str, Any],
    camera_id: str,
    root: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """
    Resolve `camera_id` from:
      1) built-in `room["cameras"]`,
      2) saved custom viewpoints in `state/custom_cameras.json`, or
      3) `"selection"` / `"_viewer_selection"` from `state/selection.json`.
    Returns a render-ready copy of `room` without ever modifying canonical files.
    """
    base = (root or get_studio_root()).resolve()
    if camera_id in room.get("cameras", {}):
        return room, camera_id

    room_id = room["room_id"]
    if camera_id in ("selection", "_viewer_selection"):
        sel = load_selection(project_id, base)
        if not sel or not sel.get("viewer_camera"):
            raise KeyError("Нет сохранённого выбора из 3D-прогулки (state/selection.json пуст).")
        room_copy = json.loads(json.dumps(room))
        vcam = dict(sel["viewer_camera"])
        vcam.setdefault("resolution", [1280, 854])
        vcam.setdefault("exposure", 1.0)
        room_copy["cameras"]["selection"] = vcam
        return room_copy, "selection"

    custom = load_custom_cameras(project_id, room_id, base)
    if camera_id in custom:
        room_copy = json.loads(json.dumps(room))
        room_copy["cameras"][camera_id] = custom[camera_id]
        return room_copy, camera_id

    avail = sorted(list(room.get("cameras", {}).keys()) + list(custom.keys()))
    raise KeyError(f"Unknown camera '{camera_id}'. Available: {avail} (plus 'selection' when saved in 3D viewer)")


def build_viewer_state_payload(
    project_id: str,
    room_id: str,
    prefer_draft: bool = True,
    root: Path | None = None,
) -> dict[str, Any]:
    """Build friendly Russian metadata payload served to the 3D walkthrough UI."""
    base = (root or get_studio_root()).resolve()
    has_draft = draft_file_path(project_id, room_id, base).exists()
    room, is_draft = load_room(project_id, room_id, prefer_draft=(prefer_draft and has_draft), root=base)
    mats = room.get("materials", {})

    def mat_info(mid: str | None) -> dict[str, Any]:
        if not mid or mid not in mats:
            return {"material_id": mid or "", "material_name": "Стандартная отделка", "hex": "#CCCCCC"}
        m = mats[mid]
        return {
            "material_id": mid,
            "material_name": m.get("name", mid),
            "hex": m.get("base_color_hex", "#CCCCCC"),
        }

    objects_meta: dict[str, Any] = {}
    for o in room.get("objects", []):
        slot_map: dict[str, Any] = {}
        for sk, mid in (o.get("materials") or {}).items():
            slot_map[sk] = {
                "slot": sk,
                "label_ru": SLOT_LABELS_RU.get(sk, sk),
                **mat_info(mid),
            }
        objects_meta[o["id"]] = {
            "kind": "object",
            "id": o["id"],
            "name": o.get("name", o["id"]),
            "category": o.get("category", ""),
            "group_id": o.get("group_id"),
            "dimensions_mm": o.get("dimensions_mm", {}),
            "position_mm": o.get("position_mm", [0, 0, 0]),
            "slots": slot_map,
        }

    walls_meta: dict[str, Any] = {}
    for w in room["geometry"].get("walls", []):
        w_slots = {
            "finish_interior": {
                "slot": "finish_interior",
                "label_ru": SLOT_LABELS_RU["finish_interior"],
                **mat_info(w.get("finish_interior")),
            }
        }
        if w.get("baseboard_material_id"):
            w_slots["baseboard_material_id"] = {
                "slot": "baseboard_material_id",
                "label_ru": SLOT_LABELS_RU["baseboard_material_id"],
                **mat_info(w.get("baseboard_material_id")),
            }
        if w.get("cornice_material_id"):
            w_slots["cornice_material_id"] = {
                "slot": "cornice_material_id",
                "label_ru": SLOT_LABELS_RU["cornice_material_id"],
                **mat_info(w.get("cornice_material_id")),
            }
        walls_meta[w["id"]] = {
            "kind": "wall",
            "id": w["id"],
            "name": w.get("name", w["id"]),
            "slots": w_slots,
        }

    floors_meta: dict[str, Any] = {}
    for fz in room["geometry"].get("floor_zones", []):
        floors_meta[fz["id"]] = {
            "kind": "floor",
            "id": fz["id"],
            "name": fz.get("name", fz["id"]),
            "slots": {
                "material_id": {
                    "slot": "material_id",
                    "label_ru": SLOT_LABELS_RU["material_id"],
                    **mat_info(fz.get("material_id")),
                }
            },
        }

    openings_meta: dict[str, Any] = {}
    for op in room["geometry"].get("openings", []):
        op_slots: dict[str, Any] = {}
        if op.get("panel_material_id"):
            op_slots["panel_material_id"] = {
                "slot": "panel_material_id",
                "label_ru": SLOT_LABELS_RU["panel_material_id"],
                **mat_info(op.get("panel_material_id")),
            }
        if op.get("frame_material_id"):
            op_slots["frame_material_id"] = {
                "slot": "frame_material_id",
                "label_ru": SLOT_LABELS_RU["frame_material_id"],
                **mat_info(op.get("frame_material_id")),
            }
        if op["kind"] == "window":
            op_slots["curtains"] = {
                "slot": "curtains",
                "label_ru": SLOT_LABELS_RU["curtains"],
                **mat_info("fabric_curtain_linen"),
            }
        openings_meta[op["id"]] = {
            "kind": "opening",
            "id": op["id"],
            "name": op.get("name", op["id"]),
            "opening_kind": op["kind"],
            "slots": op_slots,
        }

    cameras_list: list[dict[str, Any]] = []
    for cid, cspec in room.get("cameras", {}).items():
        cameras_list.append({
            "id": cid,
            "label_ru": CAMERA_LABELS_RU.get(cid, cspec.get("name", cid)),
            "custom": False,
            "position_mm": cspec["position_mm"],
            "target_mm": cspec["target_mm"],
            "fov_deg": float(cspec.get("fov_deg", 62.0)),
        })
    for cid, cspec in load_custom_cameras(project_id, room_id, base).items():
        cameras_list.append({
            "id": cid,
            "label_ru": cspec.get("name", cid),
            "custom": True,
            "position_mm": cspec["position_mm"],
            "target_mm": cspec["target_mm"],
            "fov_deg": float(cspec.get("fov_deg", 62.0)),
        })

    scene_hash = blender_engine.compute_glb_cache_key(room)
    return {
        "ok": True,
        "project_id": project_id,
        "room_id": room_id,
        "room_name_ru": room.get("name", room_id),
        "revision": room["revision"],
        "is_draft": is_draft,
        "scene_hash": scene_hash,
        "glb_url": f"/api/scene.glb?v={scene_hash}",
        "ceiling_height_mm": room["geometry"]["ceiling_height_mm"],
        "room_polygon_mm": room["geometry"]["polygon_mm"],
        "cameras": cameras_list,
        "slot_labels_ru": SLOT_LABELS_RU,
        "action_hints_ru": ACTION_HINTS_RU,
        "catalog_meta": {
            "object": objects_meta,
            "wall": walls_meta,
            "floor": floors_meta,
            "opening": openings_meta,
            "ceiling": {
                "ceiling_main": {
                    "kind": "ceiling",
                    "id": "ceiling_main",
                    "name": "Потолок",
                    "slots": {
                        "ceiling_material_id": {
                            "slot": "ceiling_material_id",
                            "label_ru": "Потолок",
                            **mat_info(room["geometry"].get("ceiling_material_id", "ceiling_matte_white")),
                        }
                    },
                }
            },
        },
        "last_selection": load_selection(project_id, base),
    }


def save_selection_payload(
    project_id: str,
    room_id: str,
    body: dict[str, Any],
    root: Path | None = None,
) -> dict[str, Any]:
    """Validate and atomically persist the designer's 3D selection note + optional canvas screenshot."""
    base = (root or get_studio_root()).resolve()
    has_draft = draft_file_path(project_id, room_id, base).exists()
    room, is_draft = load_room(project_id, room_id, prefer_draft=has_draft, root=base)
    state_payload = build_viewer_state_payload(project_id, room_id, prefer_draft=True, root=base)
    cmeta = state_payload["catalog_meta"]

    raw_items = body.get("items") or []
    clean_items: list[dict[str, Any]] = []
    for it in raw_items[:20]:
        kind = str(it.get("kind") or "object")
        eid = str(it.get("id") or "")
        slot = str(it.get("slot") or "")
        whole = bool(it.get("whole_object", False))
        ent = (cmeta.get(kind) or {}).get(eid)
        if not ent:
            continue
        slots_info = ent.get("slots") or {}
        s_info = slots_info.get(slot) if (slot and not whole) else None
        clean_items.append({
            "kind": kind,
            "id": eid,
            "slot": "whole" if whole else (slot or next(iter(slots_info.keys()), "")),
            "whole_object": whole,
            "label_ru": ent.get("name", eid),
            "slot_label_ru": SLOT_LABELS_RU["whole"] if whole else (
                (s_info or {}).get("label_ru") or SLOT_LABELS_RU.get(slot, slot or "Весь предмет")
            ),
            "current_material_id": (s_info or {}).get("material_id", ""),
            "current_material_name": (s_info or {}).get("material_name", ""),
        })

    action_hint = str(body.get("action_hint") or "").strip()
    action_hint_ru = ACTION_HINTS_RU.get(action_hint, "")
    note = str(body.get("note") or "").strip()[:500]

    vcam_raw = body.get("camera") or {}
    pos = vcam_raw.get("position_mm") or [1700, 3500, 1480]
    tgt = vcam_raw.get("target_mm") or [1700, 1500, 1100]
    fov = float(vcam_raw.get("fov_deg", 62.0))
    viewer_camera = {
        "name": "Ракурс из 3D-прогулки",
        "position_mm": [int(round(float(v))) for v in pos[:3]],
        "target_mm": [int(round(float(v))) for v in tgt[:3]],
        "fov_deg": round(max(30.0, min(95.0, fov)), 1),
        "resolution": [1280, 854],
        "exposure": 1.0,
    }

    screenshot_rel = None
    data_url = body.get("screenshot_data_url")
    if isinstance(data_url, str) and data_url.startswith("data:image/png;base64,"):
        b64 = data_url.split(",", 1)[1]
        if len(b64) < 6_000_000:
            png_bytes = base64.b64decode(b64)
            img_path = selection_screenshot_path(project_id, base)
            atomic_write_bytes(img_path, png_bytes)
            screenshot_rel = rel_posix(img_path, base)

    parts_desc = [
        f"{it['label_ru']} ({it['slot_label_ru']})" if it["slot_label_ru"] else it["label_ru"]
        for it in clean_items
    ]
    summary_bits = []
    if parts_desc:
        summary_bits.append("Выбрано: " + "; ".join(parts_desc))
    else:
        summary_bits.append("Выбран текущий ракурс в 3D-прогулке (без выделенного предмета)")
    if action_hint_ru:
        summary_bits.append(f"Действие: {action_hint_ru}")
    if note:
        summary_bits.append(f"Комментарий: «{note}»")
    summary_ru = ". ".join(summary_bits) + "."

    record = {
        "saved_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "project_id": project_id,
        "room_id": room_id,
        "room_revision": room["revision"],
        "is_draft": is_draft,
        "items": clean_items,
        "action_hint": action_hint,
        "action_hint_ru": action_hint_ru,
        "note": note,
        "viewer_camera": viewer_camera,
        "screenshot_path": screenshot_rel,
        "summary_ru": summary_ru,
    }
    atomic_write_json(selection_file_path(project_id, base), record)

    chat_prompt = "Посмотри, что я выбрала в 3D"
    if note:
        chat_prompt += f" — {note}"
    elif action_hint_ru:
        chat_prompt += f" — хочу: {action_hint_ru.lower()}"

    return {
        "ok": True,
        "saved_at": record["saved_at"],
        "summary_ru": summary_ru,
        "chat_prompt_ru": chat_prompt,
        "selection": record,
    }


# ------------------------- Local HTTP Server -------------------------

def pick_free_port(preferred: int = 8765) -> int:
    for port in (preferred, preferred + 1, preferred + 2, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return 0


def create_viewer_server(
    project_id: str,
    room_id: str,
    port: int = 8765,
    root: Path | None = None,
    follow_active: bool = False,
) -> tuple[ThreadingHTTPServer, int]:
    base = (root or get_studio_root()).resolve()
    viewer_dir = (base / "viewer").resolve()
    actual_port = pick_free_port(port)
    export_lock = threading.Lock()

    def current_target() -> tuple[str, str]:
        if not follow_active:
            return project_id, room_id
        try:
            cfg = get_studio_config(base)
            pid = cfg.get("active_project") or project_id
            st = load_project_state(pid, base)
            rid = st.get("active_room") or room_id
            return pid, rid
        except Exception:
            return project_id, room_id

    class ViewerHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Keep terminal clean

        def _send_json(self, obj: dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, raw: bytes, ctype: str, cache: str = "no-store") -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            cur_pid, cur_rid = current_target()

            try:
                if path == "/api/state":
                    payload = build_viewer_state_payload(cur_pid, cur_rid, prefer_draft=True, root=base)
                    self._send_json(payload)
                    return

                if path == "/api/scene.glb":
                    with export_lock:
                        has_draft = draft_file_path(cur_pid, cur_rid, base).exists()
                        room, _ = load_room(cur_pid, cur_rid, prefer_draft=has_draft, root=base)
                        exp = blender_engine.export_viewer_glb(cur_pid, room, force=False, root=base)
                        glb_file = base / exp["glb_path"]
                        raw = glb_file.read_bytes()
                    self._send_bytes(raw, "model/gltf-binary", cache="public, max-age=300")
                    return

                # Static assets strictly inside viewer/
                rel = "index.html" if path in ("/", "") else path.lstrip("/")
                if ".." in rel.split("/"):
                    self._send_json({"ok": False, "error": "forbidden"}, status=403)
                    return
                target = ensure_within_root(viewer_dir / rel, viewer_dir)
                if not target.exists() or not target.is_file():
                    self._send_json({"ok": False, "error": "not_found"}, status=404)
                    return
                ctype, _ = mimetypes.guess_type(str(target))
                if target.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif target.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif target.suffix == ".html":
                    ctype = "text/html; charset=utf-8"
                self._send_bytes(target.read_bytes(), ctype or "application/octet-stream", cache="no-cache")
            except Exception as exc:
                self._send_json({"ok": False, "error": type(exc).__name__, "message": str(exc)}, status=500)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            cur_pid, cur_rid = current_target()
            try:
                clen = int(self.headers.get("Content-Length", "0"))
                if clen > 10_000_000:
                    self._send_json({"ok": False, "error": "payload_too_large"}, status=413)
                    return
                raw = self.rfile.read(clen) if clen > 0 else b"{}"
                body = json.loads(raw.decode("utf-8"))

                if path == "/api/selection":
                    res = save_selection_payload(cur_pid, cur_rid, body, root=base)
                    self._send_json(res)
                    return

                if path == "/api/save-camera":
                    cam = save_custom_camera(
                        project_id=cur_pid,
                        room_id=cur_rid,
                        position_mm=body["position_mm"],
                        target_mm=body["target_mm"],
                        fov_deg=float(body.get("fov_deg", 62.0)),
                        label_ru=str(body.get("label_ru") or ""),
                        root=base,
                    )
                    self._send_json({"ok": True, "camera": cam})
                    return

                if path == "/api/clear-selection":
                    cleared = clear_selection(cur_pid, base)
                    self._send_json({"ok": True, "cleared": cleared})
                    return

                self._send_json({"ok": False, "error": "not_found"}, status=404)
            except Exception as exc:
                self._send_json({"ok": False, "error": type(exc).__name__, "message": str(exc)}, status=400)

    server = ThreadingHTTPServer(("127.0.0.1", actual_port), ViewerHandler)
    return server, actual_port


def serve_viewer_blocking(
    project_id: str,
    room_id: str,
    port: int = 8765,
    open_browser: bool = True,
    root: Path | None = None,
    follow_active: bool = False,
) -> None:
    """Export/warm GLB cache, start local server, open browser, and serve until Ctrl+C."""
    base = (root or get_studio_root()).resolve()
    has_draft = draft_file_path(project_id, room_id, base).exists()
    room, _ = load_room(project_id, room_id, prefer_draft=has_draft, root=base)
    exp = blender_engine.export_viewer_glb(project_id, room, force=False, root=base)

    server, actual_port = create_viewer_server(project_id, room_id, port=port, root=base, follow_active=follow_active)
    url = f"http://127.0.0.1:{actual_port}/"
    exp_note = "из кэша" if exp["cached"] else f"{exp['export_sec']} с"
    print(
        f"\n  InteriorStudio · 3D-прогулка готова!\n"
        f"  Проект:  {project_id} / {room_id} (rev {room['revision']})\n"
        f"  Модель:  {exp['size_kb']} КБ ({exp_note})\n"
        f"  Адрес:   {url}\n"
        f"  (Закройте это окно или нажмите Ctrl+C, когда закончите прогулку)\n",
        flush=True,
    )
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
