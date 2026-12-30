"""
InteriorStudio CLI — local chat-independent command wrapper with compact JSON I/O.

Implemented commands (Section 8 contract):
  interior doctor
  interior status
  interior inspect --room <room_id>
  interior preview --camera <camera_id> [--quality fast|draft|hq] [--draft] [--force]
  interior propose --patch <patch.json> --base <rev>
  interior validate [--draft]
  interior compare --camera <camera_id> [--quality fast|draft|hq]
  interior commit
  interior discard
  interior undo
  interior pack [--output <zip_path>]

Helper commands:
  interior overlay [--room <room_id>]
  interior catalog [--query <q>] [--category <cat>] [--rebuild]
  interior export-obj [--room <room_id>] [--draft]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

# Ensure package imports work regardless of current working directory
STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from tools.core.locking import ProjectLockError, acquire_project_lock
from tools.core.overlay import render_contour_overlay
from tools.core.patch_engine import PatchApplyError, PatchConflictError, apply_patch
from tools.core.paths import PathSecurityError, ensure_within_root, get_studio_root, project_dir, rel_posix
from tools.core.storage import (
    ExternalEditConflictError,
    atomic_write_json,
    check_external_edit,
    draft_file_path,
    get_catalog_asset_map,
    get_studio_config,
    list_history_snapshots,
    load_project_state,
    load_room,
    rebuild_catalog_db,
    room_file_path,
    save_project_state,
    save_studio_config,
    search_catalog,
    sha256_file,
    stage_and_commit_draft,
    undo_last_commit,
    verify_input_checksums,
)
from tools.core.validation import validate_patch_payload, validate_room
from tools.engines import blender_engine, polish_engine
from tools import viewer_server


def _mitsuba():
    """Lazy-load Mitsuba fallback renderer only when requested."""
    from tools.engines import mitsuba_engine
    return mitsuba_engine


def _choose_engine(args: argparse.Namespace, root: Path) -> str:
    requested = getattr(args, "engine", None)
    if requested:
        return requested
    cfg = get_studio_config(root)
    preferred = cfg.get("engine", "blender")
    if preferred == "blender" and blender_engine.find_blender_executable(root):
        return "blender"
    return "mitsuba"


def _render_with_engine(engine_name: str, project_id: str, room: dict[str, Any], camera_id: str, quality: str, force: bool, root: Path) -> dict[str, Any]:
    if engine_name == "blender":
        return blender_engine.render_preview(project_id, room, camera_id, quality=quality, force=force, root=root)
    return _mitsuba().render_preview(project_id, room, camera_id, quality=quality, force=force, root=root)


def _emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    sys.exit(exit_code)


def _resolve_project_and_room(args: argparse.Namespace, root: Path) -> tuple[str, str, dict[str, Any]]:
    cfg = get_studio_config(root)
    project_id = getattr(args, "project", None) or cfg.get("active_project")
    if not project_id:
        raise ValueError("No active project configured in studio.json and --project not specified.")
    state = load_project_state(project_id, root)
    room_id = getattr(args, "room", None) or state.get("active_room")
    if not room_id:
        raise ValueError(f"No active room in project '{project_id}' and --room not specified.")
    return project_id, room_id, state


# ------------------------- Command Handlers -------------------------

def cmd_doctor(args: argparse.Namespace, root: Path) -> None:
    import importlib.metadata
    import numpy
    import PIL
    import pymupdf

    checks: list[dict[str, Any]] = []
    # Python & packages
    checks.append({"id": "python", "status": "pass", "version": platform.python_version(), "os": platform.platform()})
    checks.append({
        "id": "core_libs",
        "status": "pass",
        "versions": {
            "pymupdf": pymupdf.__version__,
            "pillow": PIL.__version__,
            "numpy": numpy.__version__,
            "jsonschema": importlib.metadata.version("jsonschema"),
        },
    })

    # Primary portable Blender Cycles + OIDN check
    blender_exe = blender_engine.find_blender_executable(root)
    checks.append({
        "id": "engine_blender",
        "status": "pass" if blender_exe else "warn",
        "installed": bool(blender_exe),
        "portable_bundled": bool(blender_exe and str(root / "runtime" / "blender").lower() in blender_exe.lower()),
        "features": ["cycles_cpu", "openimagedenoise", "bevel_subsurf", "agx", "glb_obj_import"],
    })

    # Fallback Mitsuba 3 CPU check
    try:
        os.environ.setdefault("MI_DEFAULT_VARIANT", "scalar_rgb")
        import mitsuba as mi
        mi.set_variant("scalar_rgb")
        checks.append({
            "id": "engine_mitsuba_fallback",
            "status": "pass",
            "version": mi.__version__,
            "active_variant": "scalar_rgb",
            "offline_headless_cpu": True,
        })
    except Exception as exc:
        checks.append({
            "id": "engine_mitsuba_fallback",
            "status": "fail" if not blender_exe else "warn",
            "error": str(exc),
        })

    # Disk space at studio root
    du = shutil.disk_usage(root)
    checks.append({
        "id": "storage",
        "status": "pass" if du.free > 1_000_000_000 else "warn",
        "root_has_non_ascii": any(ord(c) > 127 for c in str(root)),
        "root_has_spaces": " " in str(root),
        "free_gb": round(du.free / (1024**3), 2),
    })

    # Catalog & active project integrity
    cfg = get_studio_config(root)
    asset_map = get_catalog_asset_map(root)
    missing_assets = [aid for aid, rp in asset_map.items() if not (root / rp).exists()]
    checks.append({
        "id": "library_catalog",
        "status": "pass" if not missing_assets else "fail",
        "indexed_assets": len(asset_map),
        "missing_assets": missing_assets,
    })

    proj_checks = {}
    if cfg.get("active_project"):
        pid = cfg["active_project"]
        csum = verify_input_checksums(pid, root)
        proj_checks = {"active_project": pid, "inputs_checksums": csum}
        checks.append({
            "id": "active_project_inputs",
            "status": "pass" if csum["ok"] else "fail",
            "checked": csum["checked"],
            "mismatches": csum["mismatches"],
        })

    ok = all(c["status"] != "fail" for c in checks)
    _emit({
        "ok": ok,
        "command": "doctor",
        "engine": cfg.get("engine", "mitsuba"),
        "checks": checks,
        "project": proj_checks,
    }, exit_code=0 if ok else 1)


def cmd_status(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, state = _resolve_project_and_room(args, root)
    room, _ = load_room(project_id, room_id, prefer_draft=False, root=root)
    dpath = draft_file_path(project_id, room_id, root)
    hist_revs = [int(p.stem.split("_")[1]) for p in list_history_snapshots(project_id, room_id, root)]
    open_conflicts = [c["id"] for c in room["conflicts"] if c["status"] != "resolved"]
    unknown_dims = [d["id"] for d in room["dimensions_registry"] if d["status"] in {"unknown", "conflict"}]

    # Short 1-sentence Russian summary for seamless handoff to a new agent without chat history
    draft_txt = f"есть черновик (rev {state['pending_draft']['draft_revision']})" if dpath.exists() and state.get("pending_draft") else "черновика нет"
    summary_ru = (
        f"Проект «{project_id}», комната «{room['name']}» ({room_id}), ревизия {room['revision']}, "
        f"камера «{state.get('active_camera')}», {draft_txt}, открытых спорных вопросов: {len(open_conflicts)}."
    )
    sel = viewer_server.load_selection(project_id, root)
    custom_cams = sorted(viewer_server.load_custom_cameras(project_id, room_id, root).keys())

    _emit({
        "ok": True,
        "command": "status",
        "summary_ru": summary_ru,
        "project_id": project_id,
        "room_id": room_id,
        "revision": room["revision"],
        "approval_status": room["approval_status"],
        "active_camera": state.get("active_camera"),
        "cameras": sorted(room["cameras"].keys()),
        "custom_cameras": custom_cams,
        "has_viewer_selection": sel is not None,
        "viewer_selection_summary": sel.get("summary_ru") if sel else None,
        "pending_draft": state.get("pending_draft") if dpath.exists() else None,
        "history_revisions": hist_revs,
        "open_conflicts": open_conflicts,
        "unconfirmed_dimensions": unknown_dims,
    })


def cmd_inspect(args: argparse.Namespace, root: Path) -> None:
    """Compact low-token summary of a single room (target <= 1-3k tokens for simple edits)."""
    project_id, room_id, state = _resolve_project_and_room(args, root)
    room, is_draft = load_room(project_id, room_id, prefer_draft=args.draft, root=root)

    objs = room["objects"]
    if args.object_id:
        objs = [o for o in objs if o["id"] == args.object_id]
    if args.category:
        objs = [o for o in objs if o["category"] == args.category]

    compact_objects = [
        {
            "id": o["id"],
            "name": o["name"],
            "category": o["category"],
            "group_id": o.get("group_id"),
            "fidelity": o["fidelity"],
            "position_mm": o["position_mm"],
            "rotation_z_deg": o["rotation_deg"][2],
            "dimensions_mm": o["dimensions_mm"],
            "materials": o["materials"],
        }
        for o in objs
    ]

    if args.full or args.material_id:
        compact_materials = {
            mid: {
                "name": m["name"],
                "kind": m["kind"],
                "color": m["base_color_hex"],
                "sku": m.get("sku", ""),
                "confidence": m.get("match_confidence", "approximate"),
            }
            for mid, m in room["materials"].items()
            if not args.material_id or mid == args.material_id
        }
    else:
        compact_materials = {mid: m["name"] for mid, m in room["materials"].items()}

    conflicts_out = (
        room["conflicts"]
        if args.full
        else [
            {"id": c["id"], "topic": c["topic"], "status": c["status"], "draft": c["selected_for_draft"]}
            for c in room["conflicts"]
        ]
    )

    unconfirmed_out = [
        (
            {
                "id": d["id"],
                "label": d["label"],
                "value_mm": d["value_mm"],
                "status": d["status"],
                "source_file": d["source_file"],
                "alternatives": d.get("alternatives", []),
            }
            if args.full
            else {"id": d["id"], "label": d["label"], "value_mm": d["value_mm"], "status": d["status"]}
        )
        for d in room["dimensions_registry"]
        if d["status"] != "confirmed"
    ]

    _emit({
        "ok": True,
        "command": "inspect",
        "project_id": project_id,
        "room_id": room_id,
        "is_draft": is_draft,
        "revision": room["revision"],
        "approval_status": room["approval_status"],
        "ceiling_height_mm": room["geometry"]["ceiling_height_mm"],
        "ceiling_height_status": room["geometry"]["ceiling_height_status"],
        "floor_zones": [
            {
                "id": z["id"],
                "material_id": z["material_id"],
                "direction_deg": z["direction_deg"],
                "status": z.get("status", "confirmed"),
            }
            for z in room["geometry"]["floor_zones"]
        ],
        "objects": compact_objects,
        "materials": compact_materials,
        "cameras": list(room["cameras"].keys()),
        "conflicts": conflicts_out,
        "unconfirmed_dimensions": unconfirmed_out,
    })


def cmd_preview(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, state = _resolve_project_and_room(args, root)
    cam_id = args.camera or state.get("active_camera")
    if not cam_id:
        raise ValueError("Camera not specified and no active_camera in state.")
    room, is_draft = load_room(project_id, room_id, prefer_draft=args.draft, root=root)
    room_for_render, resolved_cam = viewer_server.resolve_camera_into_room(project_id, room, cam_id, root)

    engine_name = _choose_engine(args, root)
    res = _render_with_engine(
        engine_name=engine_name,
        project_id=project_id,
        room=room_for_render,
        camera_id=resolved_cam,
        quality=args.quality,
        force=args.force,
        root=root,
    )
    # Persist active camera for next turn (only for named built-in/custom cameras, not ephemeral selection)
    if resolved_cam != "selection":
        state["active_camera"] = resolved_cam
        save_project_state(project_id, state, root)

    val = validate_room(room, root, get_catalog_asset_map(root))
    _emit({
        "ok": True,
        "command": "preview",
        "engine": res["engine"],
        "project_id": project_id,
        "room_id": room_id,
        "is_draft": is_draft,
        "revision": room["revision"],
        "camera_id": cam_id,
        "image_path": res["image_path"],
        "cached": res["cached"],
        "render_sec": res["render_sec"],
        "resolution": res["resolution"],
        "spp": res["spp"],
        "warnings": [w["message"] for w in val["warnings"]],
        "open_conflicts_count": val["summary"]["open_conflicts"],
    })


def cmd_propose(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, state = _resolve_project_and_room(args, root)
    pdir = project_dir(project_id, root)
    patch_path = Path(args.patch).resolve()
    if not patch_path.exists():
        _emit({"ok": False, "command": "propose", "error": f"Patch file not found: {args.patch}"}, exit_code=1)

    try:
        patch = json.loads(patch_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        _emit({"ok": False, "command": "propose", "error": f"Invalid JSON in patch: {exc}"}, exit_code=1)

    # CLI --base overrides/validates against patch base_revision
    if args.base is not None:
        if "base_revision" in patch and int(patch["base_revision"]) != int(args.base):
            _emit({
                "ok": False,
                "command": "propose",
                "error": f"CLI --base ({args.base}) disagrees with patch base_revision ({patch['base_revision']})",
            }, exit_code=1)
        patch["base_revision"] = int(args.base)

    # Strict schema + forbidden code check
    sec_errors = validate_patch_payload(patch, root)
    if sec_errors:
        _emit({"ok": False, "command": "propose", "error": "patch_validation_failed", "details": sec_errors}, exit_code=1)

    target_room = patch.get("room_id") or room_id

    with acquire_project_lock(pdir):
        state = load_project_state(project_id, root)
        check_external_edit(project_id, target_room, state, root)

        # Idempotency check on request_id
        req_id = patch["request_id"]
        pending = state.get("pending_draft")
        if pending and pending.get("request_id") == req_id and draft_file_path(project_id, target_room, root).exists():
            _emit({
                "ok": True,
                "command": "propose",
                "idempotent_replay": True,
                "request_id": req_id,
                "room_id": target_room,
                "base_revision": pending["base_revision"],
                "draft_revision": pending["draft_revision"],
                "changed_ids": pending["changed_ids"],
                "warnings": [],
            })
        if req_id in state.get("committed_requests", {}):
            prev = state["committed_requests"][req_id]
            _emit({
                "ok": True,
                "command": "propose",
                "idempotent_replay": True,
                "already_committed": True,
                "request_id": req_id,
                "room_id": prev["room_id"],
                "committed_revision": prev["revision"],
                "changed_ids": prev["changed_ids"],
                "warnings": [],
            })

        current_room, _ = load_room(project_id, target_room, prefer_draft=False, root=root)
        try:
            draft_room, meta = apply_patch(current_room, patch)
        except PatchConflictError as exc:
            _emit({
                "ok": False,
                "command": "propose",
                "error": "base_revision_conflict",
                "message": str(exc),
                "diff_summary": exc.diff_summary,
            }, exit_code=2)
        except PatchApplyError as exc:
            _emit({"ok": False, "command": "propose", "error": "patch_apply_error", "message": str(exc)}, exit_code=1)

        # Validate resulting draft room BEFORE saving draft
        val = validate_room(draft_room, root, get_catalog_asset_map(root))
        if not val["ok"]:
            _emit({
                "ok": False,
                "command": "propose",
                "error": "draft_room_invalid",
                "errors": val["errors"],
            }, exit_code=1)

        dpath = draft_file_path(project_id, target_room, root)
        atomic_write_json(dpath, draft_room)
        state["active_room"] = target_room
        state["pending_draft"] = {
            "request_id": req_id,
            "room_id": target_room,
            "base_revision": meta["base_revision"],
            "draft_revision": meta["draft_revision"],
            "changed_ids": meta["changed_ids"],
            "changes": meta["changes"],
            "note": patch.get("note", ""),
        }
        save_project_state(project_id, state, root)

    _emit({
        "ok": True,
        "command": "propose",
        "idempotent_replay": False,
        "project_id": project_id,
        "room_id": target_room,
        "request_id": req_id,
        "base_revision": meta["base_revision"],
        "draft_revision": meta["draft_revision"],
        "changed_ids": meta["changed_ids"],
        "changes": meta["changes"],
        "warnings": [w["message"] for w in val["warnings"]],
    })


def cmd_validate(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, state = _resolve_project_and_room(args, root)
    use_draft = args.draft or (draft_file_path(project_id, room_id, root).exists() and not args.committed)
    room, is_draft = load_room(project_id, room_id, prefer_draft=use_draft, root=root)
    val = validate_room(room, root, get_catalog_asset_map(root))
    csum = verify_input_checksums(project_id, root)
    ok = val["ok"] and csum["ok"]
    _emit({
        "ok": ok,
        "command": "validate",
        "project_id": project_id,
        "room_id": room_id,
        "is_draft": is_draft,
        "revision": room["revision"],
        "approval_status": room["approval_status"],
        "inputs_checksums": csum,
        **val,
    }, exit_code=0 if ok else 1)


def cmd_compare(args: argparse.Namespace, root: Path) -> None:
    """Render committed (before) and draft (after) under IDENTICAL camera, light, seed, and exposure."""
    project_id, room_id, state = _resolve_project_and_room(args, root)
    dpath = draft_file_path(project_id, room_id, root)
    if not dpath.exists():
        _emit({"ok": False, "command": "compare", "error": "No pending draft to compare. Run `interior propose` first."}, exit_code=1)

    cam_id = args.camera or state.get("active_camera")
    committed_room, _ = load_room(project_id, room_id, prefer_draft=False, root=root)
    draft_room, _ = load_room(project_id, room_id, prefer_draft=True, root=root)

    committed_for_render, resolved_cam = viewer_server.resolve_camera_into_room(project_id, committed_room, cam_id, root)

    # Enforce identical camera, lights, and exposure for fair visual material comparison!
    draft_for_render = json.loads(json.dumps(draft_room))
    draft_for_render["cameras"][resolved_cam] = committed_for_render["cameras"][resolved_cam]
    draft_for_render["lights"] = committed_for_render["lights"]

    engine_name = _choose_engine(args, root)
    r_before = _render_with_engine(engine_name, project_id, committed_for_render, resolved_cam, quality=args.quality, force=args.force, root=root)
    r_after = _render_with_engine(engine_name, project_id, draft_for_render, resolved_cam, quality=args.quality, force=args.force, root=root)

    pdir = project_dir(project_id, root)
    comp_path = pdir / "previews" / f"compare_{room_id}_{cam_id}_r{committed_room['revision']}_to_r{draft_room['revision']}.png"
    diff_info = _mitsuba().make_comparison_image(
        root / r_before["image_path"],
        root / r_after["image_path"],
        comp_path,
        before_label=f"ДО (rev {committed_room['revision']} · {cam_id})",
        after_label=f"ПОСЛЕ (черновик rev {draft_room['revision']} · {cam_id})",
    )

    pending = state.get("pending_draft") or {}
    _emit({
        "ok": True,
        "command": "compare",
        "project_id": project_id,
        "room_id": room_id,
        "camera_id": cam_id,
        "locked_camera_light_exposure": True,
        "changed_ids": pending.get("changed_ids", []),
        "before_image": r_before["image_path"],
        "after_image": r_after["image_path"],
        "comparison_image": rel_posix(comp_path, root),
        "render_sec_before": r_before["render_sec"],
        "render_sec_after": r_after["render_sec"],
        "diff": diff_info,
    })


def cmd_commit(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, state = _resolve_project_and_room(args, root)
    pdir = project_dir(project_id, root)
    with acquire_project_lock(pdir):
        state = load_project_state(project_id, root)
        dpath = draft_file_path(project_id, room_id, root)
        if not dpath.exists():
            _emit({"ok": False, "command": "commit", "error": "No pending draft to commit."}, exit_code=1)

        draft_room = json.loads(dpath.read_text(encoding="utf-8"))
        val = validate_room(draft_room, root, get_catalog_asset_map(root))
        if not val["ok"]:
            _emit({"ok": False, "command": "commit", "error": "validation_failed", "errors": val["errors"]}, exit_code=1)

        # Optional render sanity check before pointer switch (if --verify-render set)
        cam_id = state.get("active_camera") or next(iter(draft_room["cameras"].keys()))
        verify_preview = None
        if args.verify_render:
            verify_preview = _render_with_engine(_choose_engine(args, root), project_id, draft_room, cam_id, quality="fast", force=False, root=root)

        res = stage_and_commit_draft(project_id, room_id, draft_room, state, root)
        changed_ids = []
        if verify_preview:
            changed_ids.append(verify_preview["image_path"])

    _emit({
        "ok": True,
        "command": "commit",
        "project_id": project_id,
        "room_id": room_id,
        **res,
        "verified_preview": verify_preview["image_path"] if verify_preview else None,
        "warnings": [w["message"] for w in val["warnings"]],
    })


def cmd_discard(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    pdir = project_dir(project_id, root)
    with acquire_project_lock(pdir):
        state = load_project_state(project_id, root)
        dpath = draft_file_path(project_id, room_id, root)
        existed = dpath.exists()
        dpath.unlink(missing_ok=True)
        pending = state.get("pending_draft")
        if pending and pending.get("room_id") == room_id:
            state["pending_draft"] = None
            save_project_state(project_id, state, root)
    _emit({
        "ok": True,
        "command": "discard",
        "project_id": project_id,
        "room_id": room_id,
        "discarded": existed,
        "current_revision": state.get("current_revision"),
    })


def cmd_undo(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    pdir = project_dir(project_id, root)
    with acquire_project_lock(pdir):
        state = load_project_state(project_id, root)
        res = undo_last_commit(project_id, room_id, state, root)
    _emit({
        "ok": True,
        "command": "undo",
        "project_id": project_id,
        "room_id": room_id,
        **res,
    })


def cmd_pack(args: argparse.Namespace, root: Path) -> None:
    """
    Create a clean portable archive of InteriorStudio (excluding .venv, caches,
    temp locks, __pycache__, and absolute dev paths) ready to move to another PC!
    """
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    pdir = project_dir(project_id, root)
    out_zip = Path(args.output) if args.output else (pdir / "approved" / f"{project_id}_portable.zip")
    out_zip = ensure_within_root(out_zip, root)
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    # Refresh catalog SQLite before packing so archive is clean and consistent
    rebuild_catalog_db(root)

    EXCLUDE_PARTS = {".venv", "__pycache__", ".staging", ".pytest_cache", ".git", "runtime", "engine"}
    EXCLUDE_NAMES = {".write.lock", "selection.json", "selection_view.png"}

    files_packed = 0
    tmp_zip = out_zip.with_suffix(".tmp.zip")
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(root)
            if any(part in EXCLUDE_PARTS for part in rel.parts):
                continue
            if item.name in EXCLUDE_NAMES or item.resolve() == out_zip.resolve() or item.resolve() == tmp_zip.resolve():
                continue
            if not args.include_previews and "previews" in rel.parts:
                continue
            zf.write(item, arcname=rel.as_posix())
            files_packed += 1

    os.replace(tmp_zip, out_zip)
    _emit({
        "ok": True,
        "command": "pack",
        "project_id": project_id,
        "archive_path": rel_posix(out_zip, root),
        "files_packed": files_packed,
        "size_mb": round(out_zip.stat().st_size / (1024 * 1024), 2),
        "sha256": sha256_file(out_zip),
    })


def cmd_overlay(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    res = render_contour_overlay(project_id, room_id, root)
    _emit({"command": "overlay", "project_id": project_id, "room_id": room_id, **res})


def cmd_catalog(args: argparse.Namespace, root: Path) -> None:
    if args.rebuild:
        info = rebuild_catalog_db(root)
        _emit({"ok": True, "command": "catalog", "rebuilt": True, **info})
    items = search_catalog(query=args.query or "", category=args.category or "", root=root)
    _emit({"ok": True, "command": "catalog", "count": len(items), "items": items})


def cmd_polish(args: argparse.Namespace, root: Path) -> None:
    """Optional Variant 3 AI editorial finish on top of a verified 3D render."""
    project_id, room_id, state = _resolve_project_and_room(args, root)
    cam_id = args.camera or state.get("active_camera")
    if not cam_id:
        raise ValueError("Camera not specified and no active_camera in state.")
    room, is_draft = load_room(project_id, room_id, prefer_draft=args.draft, root=root)
    room_for_render, resolved_cam = viewer_server.resolve_camera_into_room(project_id, room, cam_id, root)
    engine_name = _choose_engine(args, root)
    base_render = _render_with_engine(engine_name, project_id, room_for_render, resolved_cam, quality=args.quality, force=False, root=root)
    res = polish_engine.polish_render_image(
        project_id=project_id,
        room=room_for_render,
        camera_id=resolved_cam,
        source_image_rel=base_render["image_path"],
        style=args.style,
        provider=args.provider,
        root=root,
    )
    _emit({"command": "polish", "project_id": project_id, "room_id": room_id, "camera_id": resolved_cam, "is_draft": is_draft, **res}, exit_code=0 if res.get("ok") else 1)


def cmd_view(args: argparse.Namespace, root: Path) -> None:
    """Export interactive .glb and launch offline local 3D walkthrough viewer in browser."""
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    if args.export_only:
        has_draft = draft_file_path(project_id, room_id, root).exists()
        room, is_draft = load_room(project_id, room_id, prefer_draft=(args.draft or has_draft), root=root)
        exp = blender_engine.export_viewer_glb(project_id, room, force=args.force, root=root)
        _emit({
            "ok": True,
            "command": "view",
            "mode": "export_only",
            "project_id": project_id,
            "room_id": room_id,
            "is_draft": is_draft,
            "revision": room["revision"],
            **exp,
        })
        return
    viewer_server.serve_viewer_blocking(
        project_id=project_id,
        room_id=room_id,
        port=args.port,
        open_browser=not args.no_browser,
        root=root,
        follow_active=(not args.project and not args.room),
    )


def cmd_selection(args: argparse.Namespace, root: Path) -> None:
    """Read (or clear) the designer's latest 'Умная записка' selection from the 3D walkthrough."""
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    if args.clear:
        cleared = viewer_server.clear_selection(project_id, root)
        _emit({"ok": True, "command": "selection", "project_id": project_id, "cleared": cleared})
        return
    sel = viewer_server.load_selection(project_id, root)
    custom_cams = list(viewer_server.load_custom_cameras(project_id, room_id, root).values())
    _emit({
        "ok": True,
        "command": "selection",
        "project_id": project_id,
        "room_id": room_id,
        "has_selection": sel is not None,
        "selection": sel,
        "custom_cameras": [{"id": c["id"], "name": c["name"], "created_at": c.get("created_at")} for c in custom_cams],
        "render_hint": "Используйте `--camera selection` для рендера с ракурса выбора или `--camera custom_view_N` для сохранённого ракурса.",
    })


def cmd_cameras(args: argparse.Namespace, root: Path) -> None:
    """List built-in and saved custom 3D-walkthrough cameras for the room."""
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    room, _ = load_room(project_id, room_id, prefer_draft=False, root=root)
    built_in = [
        {"id": cid, "name": c.get("name", cid), "custom": False, "position_mm": c["position_mm"], "target_mm": c["target_mm"]}
        for cid, c in room.get("cameras", {}).items()
    ]
    custom = [
        {"id": cid, "name": c.get("name", cid), "custom": True, "position_mm": c["position_mm"], "target_mm": c["target_mm"], "created_at": c.get("created_at")}
        for cid, c in viewer_server.load_custom_cameras(project_id, room_id, root).items()
    ]
    has_sel = viewer_server.load_selection(project_id, root) is not None
    _emit({
        "ok": True,
        "command": "cameras",
        "project_id": project_id,
        "room_id": room_id,
        "cameras": built_in + custom,
        "has_selection_camera": has_sel,
    })


def cmd_projects(args: argparse.Namespace, root: Path) -> None:
    """List all projects inside projects/ and mark the active project."""
    cfg = get_studio_config(root)
    active = cfg.get("active_project")
    p_root = root / "projects"
    items = []
    if p_root.exists():
        for p in sorted(p_root.iterdir()):
            if not p.is_dir() or not (p / "state" / "state.json").exists():
                continue
            try:
                st = load_project_state(p.name, root)
                r_id = st.get("active_room")
                r_name = r_id
                if r_id:
                    rm, _ = load_room(p.name, r_id, prefer_draft=False, root=root)
                    r_name = rm.get("name", r_id)
                items.append({
                    "project_id": p.name,
                    "active": p.name == active,
                    "active_room": r_id,
                    "room_name": r_name,
                    "revision": st.get("current_revision", 1),
                    "active_camera": st.get("active_camera"),
                })
            except Exception as exc:
                items.append({"project_id": p.name, "active": p.name == active, "error": str(exc)})
    _emit({"ok": True, "command": "projects", "active_project": active, "projects": items})


def cmd_use(args: argparse.Namespace, root: Path) -> None:
    """Switch active project in studio.json."""
    pid = args.project_id
    pdir = project_dir(pid, root)
    if not (pdir / "state" / "state.json").exists():
        _emit({"ok": False, "command": "use", "error": f"Project '{pid}' not found"}, exit_code=1)
    cfg = get_studio_config(root)
    cfg["active_project"] = pid
    save_studio_config(cfg, root)
    st = load_project_state(pid, root)
    _emit({
        "ok": True,
        "command": "use",
        "active_project": pid,
        "active_room": st.get("active_room"),
        "active_camera": st.get("active_camera"),
    })


def cmd_export_obj(args: argparse.Namespace, root: Path) -> None:
    project_id, room_id, _ = _resolve_project_and_room(args, root)
    room, is_draft = load_room(project_id, room_id, prefer_draft=args.draft, root=root)
    pdir = project_dir(project_id, root)
    out_obj = pdir / "engine" / f"{room_id}_r{room['revision']}.obj"
    res = _mitsuba().export_room_obj(room, out_obj, root)
    _emit({"ok": True, "command": "export-obj", "project_id": project_id, "room_id": room_id, "is_draft": is_draft, **res})


# ------------------------- Argument Parser -------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="interior", description="InteriorStudio local 3D workflow CLI")
    p.add_argument("--project", help="Project ID (defaults to active_project in studio.json)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Check environment, renderer, storage, catalog, and checksums")
    sub.add_parser("status", help="Show active project, room, camera, revision, and pending draft")

    p_ins = sub.add_parser("inspect", help="Compact low-token summary of a room")
    p_ins.add_argument("--room", help="Room ID")
    p_ins.add_argument("--draft", action="store_true", help="Inspect pending draft if present")
    p_ins.add_argument("--full", action="store_true", help="Include verbose material specs and conflict options")
    p_ins.add_argument("--object-id", help="Filter by object ID")
    p_ins.add_argument("--category", help="Filter by object category")
    p_ins.add_argument("--material-id", help="Filter by material ID")

    p_prev = sub.add_parser("preview", help="Render or fetch cached preview for a camera")
    p_prev.add_argument("--room", help="Room ID")
    p_prev.add_argument("--camera", help="Camera ID")
    p_prev.add_argument("--quality", choices=["fast", "draft", "hq"], default="fast")
    p_prev.add_argument("--engine", choices=["blender", "mitsuba"], help="Override render engine")
    p_prev.add_argument("--draft", action="store_true", help="Render pending draft instead of committed version")
    p_prev.add_argument("--force", action="store_true", help="Bypass render cache")

    p_prop = sub.add_parser("propose", help="Validate and stage a declarative JSON patch as draft")
    p_prop.add_argument("--room", help="Room ID")
    p_prop.add_argument("--patch", required=True, help="Path to declarative patch JSON")
    p_prop.add_argument("--base", type=int, help="Expected base revision for concurrency check")

    p_val = sub.add_parser("validate", help="Run schema, asset, geometry, and approval checks")
    p_val.add_argument("--room", help="Room ID")
    p_val.add_argument("--draft", action="store_true", help="Validate pending draft")
    p_val.add_argument("--committed", action="store_true", help="Validate committed version even if draft exists")

    p_cmp = sub.add_parser("compare", help="Render locked-camera Before/After comparison for pending draft")
    p_cmp.add_argument("--room", help="Room ID")
    p_cmp.add_argument("--camera", required=True, help="Camera ID")
    p_cmp.add_argument("--quality", choices=["fast", "draft", "hq"], default="fast")
    p_cmp.add_argument("--engine", choices=["blender", "mitsuba"], help="Override render engine")
    p_cmp.add_argument("--force", action="store_true")

    p_com = sub.add_parser("commit", help="Atomically commit pending draft with 3-step history retention")
    p_com.add_argument("--room", help="Room ID")
    p_com.add_argument("--verify-render", action="store_true", help="Run fast control render before switching pointer")

    p_dis = sub.add_parser("discard", help="Discard pending draft without touching committed version")
    p_dis.add_argument("--room", help="Room ID")

    p_und = sub.add_parser("undo", help="Roll back to previous saved version from bounded history")
    p_und.add_argument("--room", help="Room ID")

    p_pack = sub.add_parser("pack", help="Pack clean portable archive without caches/venv/dev paths")
    p_pack.add_argument("--output", help="Output zip path relative to studio root")
    p_pack.add_argument("--include-previews", action="store_true")

    p_ov = sub.add_parser("overlay", help="Render redacted contour overlay on measurements PDF")
    p_ov.add_argument("--room", help="Room ID")

    p_cat = sub.add_parser("catalog", help="Search or rebuild local SQLite asset catalog")
    p_cat.add_argument("--query", default="")
    p_cat.add_argument("--category", default="")
    p_cat.add_argument("--rebuild", action="store_true")

    p_pol = sub.add_parser("polish", help="Optional editorial AI presentation polish on top of exact 3D render")
    p_pol.add_argument("--room", help="Room ID")
    p_pol.add_argument("--camera", help="Camera ID")
    p_pol.add_argument("--style", choices=["warm_daylight", "evening_cozy", "editorial"], default="warm_daylight")
    p_pol.add_argument("--quality", choices=["fast", "draft", "hq"], default="draft")
    p_pol.add_argument("--engine", choices=["blender", "mitsuba"], help="Base 3D render engine")
    p_pol.add_argument("--provider", choices=["auto", "gemini", "offline"], default="auto")
    p_pol.add_argument("--draft", action="store_true")

    p_obj = sub.add_parser("export-obj", help="Export canonical room geometry to Wavefront OBJ")
    p_obj.add_argument("--room", help="Room ID")
    p_obj.add_argument("--draft", action="store_true")

    p_view = sub.add_parser("view", help="Open interactive offline 3D walkthrough viewer in browser")
    p_view.add_argument("--room", help="Room ID")
    p_view.add_argument("--port", type=int, default=8765, help="Localhost port (default 8765)")
    p_view.add_argument("--no-browser", action="store_true", help="Start server without auto-opening browser")
    p_view.add_argument("--export-only", action="store_true", help="Export viewer .glb headlessly and exit")
    p_view.add_argument("--draft", action="store_true", help="Export pending draft if present")
    p_view.add_argument("--force", action="store_true", help="Force re-export of .glb")

    p_sel = sub.add_parser("selection", help="Read (or clear) the designer's latest 3D walkthrough selection")
    p_sel.add_argument("--room", help="Room ID")
    p_sel.add_argument("--clear", action="store_true", help="Clear saved 3D selection")

    p_cams = sub.add_parser("cameras", help="List built-in and saved custom 3D walkthrough viewpoints")
    p_cams.add_argument("--room", help="Room ID")

    sub.add_parser("projects", help="List available interior projects")
    p_use = sub.add_parser("use", help="Switch active project in studio.json")
    p_use.add_argument("project_id", help="Target project ID")
    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = get_studio_root()

    handlers = {
        "doctor": cmd_doctor,
        "status": cmd_status,
        "inspect": cmd_inspect,
        "preview": cmd_preview,
        "propose": cmd_propose,
        "validate": cmd_validate,
        "compare": cmd_compare,
        "commit": cmd_commit,
        "discard": cmd_discard,
        "undo": cmd_undo,
        "pack": cmd_pack,
        "overlay": cmd_overlay,
        "catalog": cmd_catalog,
        "polish": cmd_polish,
        "export-obj": cmd_export_obj,
        "view": cmd_view,
        "selection": cmd_selection,
        "cameras": cmd_cameras,
        "projects": cmd_projects,
        "use": cmd_use,
    }
    try:
        handlers[args.cmd](args, root)
    except (ProjectLockError, ExternalEditConflictError, PathSecurityError) as exc:
        _emit({"ok": False, "command": args.cmd, "error": type(exc).__name__, "message": str(exc)}, exit_code=2)
    except Exception as exc:
        _emit({"ok": False, "command": args.cmd, "error": type(exc).__name__, "message": str(exc)}, exit_code=1)


if __name__ == "__main__":
    main()
