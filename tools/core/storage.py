"""
Atomic versioned storage, bounded 3-step history, preview cache eviction,
SHA-256 content-addressed library/assets, and rebuildable SQLite catalog.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

from .paths import ensure_within_root, get_studio_root, project_dir, rel_posix

MAX_HISTORY_VERSIONS = 3
MAX_PREVIEWS_PER_CAMERA = 3
MAX_PREVIEW_CACHE_BYTES = 80 * 1024 * 1024  # 80 MB total preview cache cap


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_json(data: Any) -> str:
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically via temp file in the same directory + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class ExternalEditConflictError(RuntimeError):
    """Raised when a canonical room JSON was modified outside InteriorStudio CLI."""


# ------------------------- Content-Addressed Library -------------------------

def ingest_asset_file(src_path: Path, asset_id: str, category: str, metadata: dict[str, Any] | None = None, root: Path | None = None) -> dict[str, Any]:
    """
    Copy a source file into library/assets/ deduplicated by SHA-256 and write a
    durable JSON card in library/cards/<asset_id>.json. Originals are NEVER modified.
    """
    base = (root or get_studio_root()).resolve()
    assets_dir = ensure_within_root(base / "library" / "assets", base)
    cards_dir = ensure_within_root(base / "library" / "cards", base)
    assets_dir.mkdir(parents=True, exist_ok=True)
    cards_dir.mkdir(parents=True, exist_ok=True)

    digest = sha256_file(src_path)
    ext = src_path.suffix.lower() or ".bin"
    stored_name = f"{digest[:16]}{ext}"
    stored_path = assets_dir / stored_name
    if not stored_path.exists():
        atomic_write_bytes(stored_path, src_path.read_bytes())

    card = {
        "asset_id": asset_id,
        "category": category,
        "sha256": digest,
        "rel_path": rel_posix(stored_path, base),
        "original_name": src_path.name,
        "size_bytes": stored_path.stat().st_size,
        "metadata": metadata or {},
    }
    atomic_write_json(cards_dir / f"{asset_id}.json", card)
    return card


def rebuild_catalog_db(root: Path | None = None) -> dict[str, Any]:
    """Rebuild library/catalog.sqlite deterministically from library/cards/*.json."""
    base = (root or get_studio_root()).resolve()
    cards_dir = ensure_within_root(base / "library" / "cards", base)
    cards_dir.mkdir(parents=True, exist_ok=True)
    db_path = ensure_within_root(base / "library" / "catalog.sqlite", base)
    tmp_db = db_path.with_suffix(".sqlite.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(str(tmp_db))
    try:
        conn.execute(
            """
            CREATE TABLE assets (
                asset_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                original_name TEXT,
                size_bytes INTEGER,
                metadata_json TEXT
            )
            """
        )
        conn.execute("CREATE INDEX idx_assets_category ON assets(category)")
        conn.execute("CREATE INDEX idx_assets_sha ON assets(sha256)")
        count = 0
        for card_path in sorted(cards_dir.glob("*.json")):
            card = json.loads(card_path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT OR REPLACE INTO assets VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    card["asset_id"],
                    card.get("category", "misc"),
                    card["sha256"],
                    card["rel_path"],
                    card.get("original_name", ""),
                    int(card.get("size_bytes", 0)),
                    json.dumps(card.get("metadata", {}), ensure_ascii=False),
                ),
            )
            count += 1
        conn.commit()
    finally:
        conn.close()

    os.replace(tmp_db, db_path)
    return {"db_path": rel_posix(db_path, base), "indexed_cards": count}


def get_catalog_asset_map(root: Path | None = None) -> dict[str, str]:
    """Return {asset_id: rel_path} from catalog.sqlite (auto-rebuilding if missing)."""
    base = (root or get_studio_root()).resolve()
    db_path = ensure_within_root(base / "library" / "catalog.sqlite", base)
    if not db_path.exists():
        rebuild_catalog_db(base)
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT asset_id, rel_path FROM assets").fetchall()
        return {r[0]: r[1] for r in rows}
    finally:
        conn.close()


def search_catalog(query: str = "", category: str = "", root: Path | None = None) -> list[dict[str, Any]]:
    base = (root or get_studio_root()).resolve()
    db_path = ensure_within_root(base / "library" / "catalog.sqlite", base)
    if not db_path.exists():
        rebuild_catalog_db(base)
    conn = sqlite3.connect(str(db_path))
    try:
        sql = "SELECT asset_id, category, sha256, rel_path, original_name, metadata_json FROM assets WHERE 1=1"
        params: list[Any] = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        if query:
            like = f"%{query}%"
            sql += " AND (asset_id LIKE ? OR original_name LIKE ? OR metadata_json LIKE ?)"
            params.extend([like, like, like])
        sql += " ORDER BY asset_id"
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "asset_id": r[0],
                "category": r[1],
                "sha256": r[2],
                "rel_path": r[3],
                "original_name": r[4],
                "metadata": json.loads(r[5] or "{}"),
            }
            for r in rows
        ]
    finally:
        conn.close()


# ------------------------- Project State & History -------------------------

def get_studio_config(root: Path | None = None) -> dict[str, Any]:
    base = (root or get_studio_root()).resolve()
    cfg_path = ensure_within_root(base / "studio.json", base)
    if cfg_path.exists():
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    return {"active_project": None, "engine": "mitsuba"}


def save_studio_config(cfg: dict[str, Any], root: Path | None = None) -> None:
    base = (root or get_studio_root()).resolve()
    cfg_path = ensure_within_root(base / "studio.json", base)
    atomic_write_json(cfg_path, cfg)


def load_project_state(project_id: str, root: Path | None = None) -> dict[str, Any]:
    pdir = project_dir(project_id, root)
    state_path = pdir / "state" / "state.json"
    if not state_path.exists():
        raise FileNotFoundError(f"Project '{project_id}' state not found at {state_path}")
    return json.loads(state_path.read_text(encoding="utf-8"))


def save_project_state(project_id: str, state: dict[str, Any], root: Path | None = None) -> None:
    pdir = project_dir(project_id, root)
    atomic_write_json(pdir / "state" / "state.json", state)


def room_file_path(project_id: str, room_id: str, root: Path | None = None) -> Path:
    pdir = project_dir(project_id, root)
    return ensure_within_root(pdir / "rooms" / f"{room_id}.json", root)


def draft_file_path(project_id: str, room_id: str, root: Path | None = None) -> Path:
    pdir = project_dir(project_id, root)
    return ensure_within_root(pdir / "state" / f"draft_{room_id}.json", root)


def check_external_edit(project_id: str, room_id: str, state: dict[str, Any], root: Path | None = None) -> None:
    """Detect if the canonical room JSON was modified externally and halt overwrite."""
    rpath = room_file_path(project_id, room_id, root)
    if not rpath.exists():
        return
    expected = state.get("room_hashes", {}).get(room_id)
    if not expected:
        return
    actual = sha256_file(rpath)
    if actual != expected:
        raise ExternalEditConflictError(
            f"External edit detected on {rpath.name} (expected sha256 {expected[:12]}, got {actual[:12]}). "
            "Overwrite halted to prevent data loss."
        )


def load_room(project_id: str, room_id: str, prefer_draft: bool = False, root: Path | None = None) -> tuple[dict[str, Any], bool]:
    if prefer_draft:
        dpath = draft_file_path(project_id, room_id, root)
        if dpath.exists():
            return json.loads(dpath.read_text(encoding="utf-8")), True
    rpath = room_file_path(project_id, room_id, root)
    if not rpath.exists():
        raise FileNotFoundError(f"Room '{room_id}' not found in project '{project_id}'")
    return json.loads(rpath.read_text(encoding="utf-8")), False


def list_history_snapshots(project_id: str, room_id: str, root: Path | None = None) -> list[Path]:
    """Return history snapshot paths sorted oldest -> newest."""
    pdir = project_dir(project_id, root)
    hdir = pdir / "history" / room_id
    if not hdir.exists():
        return []
    snaps = sorted(hdir.glob("rev_*.json"), key=lambda p: int(p.stem.split("_")[1]))
    return snaps


def stage_and_commit_draft(
    project_id: str,
    room_id: str,
    draft_room: dict[str, Any],
    state: dict[str, Any],
    root: Path | None = None,
) -> dict[str, Any]:
    """
    Atomic commit protocol (Section 4):
      1. Detect external edits on current room JSON.
      2. Stage new room + previous history snapshot in a temporary directory inside project.
      3. Verify staged JSON integrity and revision monotonicity.
      4. Save current version into history/ first, then atomically swap current room file.
      5. Clear draft file & update state pointer.
      6. Prune displaced history LAST so exactly MAX_HISTORY_VERSIONS (3) previous versions remain!
    """
    base = (root or get_studio_root()).resolve()
    pdir = project_dir(project_id, base)
    check_external_edit(project_id, room_id, state, base)

    current_path = room_file_path(project_id, room_id, base)
    current_room = json.loads(current_path.read_text(encoding="utf-8"))
    old_rev = int(current_room["revision"])
    new_rev = int(draft_room["revision"])
    if new_rev <= old_rev:
        raise ValueError(f"Draft revision ({new_rev}) must exceed current revision ({old_rev})")

    # Stage inside temporary directory before switching pointers
    stage_root = pdir / "state" / ".staging"
    stage_root.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=f"commit_{room_id}_", dir=str(stage_root)))
    try:
        staged_new = stage_dir / f"{room_id}.json"
        staged_hist = stage_dir / f"rev_{old_rev:04d}.json"
        atomic_write_json(staged_new, draft_room)
        atomic_write_json(staged_hist, current_room)

        # Verify both staged files parse cleanly and match expected revisions
        v_new = json.loads(staged_new.read_text(encoding="utf-8"))
        v_hist = json.loads(staged_hist.read_text(encoding="utf-8"))
        assert int(v_new["revision"]) == new_rev
        assert int(v_hist["revision"]) == old_rev

        # Step 4: Move previous snapshot into history/ BEFORE replacing current
        hdir = pdir / "history" / room_id
        hdir.mkdir(parents=True, exist_ok=True)
        hist_target = hdir / f"rev_{old_rev:04d}.json"
        os.replace(staged_hist, hist_target)

        # Atomically switch current room file
        os.replace(staged_new, current_path)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    # Clear pending draft
    dpath = draft_file_path(project_id, room_id, base)
    dpath.unlink(missing_ok=True)

    # Update state metadata atomically
    state.setdefault("room_hashes", {})[room_id] = sha256_file(current_path)
    state["current_revision"] = new_rev
    pending = state.get("pending_draft")
    if pending and pending.get("room_id") == room_id:
        req_id = pending.get("request_id")
        if req_id:
            state.setdefault("committed_requests", {})[req_id] = {
                "revision": new_rev,
                "room_id": room_id,
                "changed_ids": pending.get("changed_ids", []),
                "committed_at": time.time(),
            }
        state["pending_draft"] = None
    save_project_state(project_id, state, base)

    # Step 6: Prune displaced history LAST (keep EXACTLY MAX_HISTORY_VERSIONS=3 previous snapshots)
    pruned: list[str] = []
    snaps = list_history_snapshots(project_id, room_id, base)
    while len(snaps) > MAX_HISTORY_VERSIONS:
        oldest = snaps.pop(0)
        oldest.unlink(missing_ok=True)
        pruned.append(oldest.name)

    remaining = [int(p.stem.split("_")[1]) for p in list_history_snapshots(project_id, room_id, base)]
    return {
        "previous_revision": old_rev,
        "committed_revision": new_rev,
        "history_revisions": remaining,
        "pruned_history": pruned,
    }


def undo_last_commit(project_id: str, room_id: str, state: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """Restore the most recent saved snapshot from history/ (works all the way to the oldest of 3)."""
    base = (root or get_studio_root()).resolve()
    check_external_edit(project_id, room_id, state, base)

    snaps = list_history_snapshots(project_id, room_id, base)
    if not snaps:
        raise ValueError("No saved history versions available to undo.")

    latest_snap = snaps[-1]
    restored_room = json.loads(latest_snap.read_text(encoding="utf-8"))
    current_path = room_file_path(project_id, room_id, base)
    current_room = json.loads(current_path.read_text(encoding="utf-8"))
    from_rev = int(current_room["revision"])
    to_rev = int(restored_room["revision"])

    # Atomically replace current room with restored snapshot, then remove that snapshot from history
    atomic_write_json(current_path, restored_room)
    latest_snap.unlink(missing_ok=True)

    # Also discard any stale pending draft tied to the rolled-back revision
    dpath = draft_file_path(project_id, room_id, base)
    dpath.unlink(missing_ok=True)

    state.setdefault("room_hashes", {})[room_id] = sha256_file(current_path)
    state["current_revision"] = to_rev
    if state.get("pending_draft") and state["pending_draft"].get("room_id") == room_id:
        state["pending_draft"] = None
    save_project_state(project_id, state, base)

    remaining = [int(p.stem.split("_")[1]) for p in list_history_snapshots(project_id, room_id, base)]
    return {
        "rolled_back_from": from_rev,
        "restored_revision": to_rev,
        "remaining_history_revisions": remaining,
    }


def prune_preview_cache(project_id: str, camera_id: str, root: Path | None = None) -> dict[str, Any]:
    """
    Enforce preview cache caps (Section 4):
      - At most MAX_PREVIEWS_PER_CAMERA (3) draft images per named camera
      - Total previews/ size <= MAX_PREVIEW_CACHE_BYTES
      - NEVER touches approved/ or library/assets/
    """
    pdir = project_dir(project_id, root)
    prev_dir = pdir / "previews"
    if not prev_dir.exists():
        return {"evicted": []}

    evicted: list[str] = []
    cam_files = sorted(
        [p for p in prev_dir.glob(f"*_{camera_id}_*.png") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
    )
    while len(cam_files) > MAX_PREVIEWS_PER_CAMERA:
        old = cam_files.pop(0)
        old.unlink(missing_ok=True)
        evicted.append(old.name)

    # Total cache size enforcement
    all_files = sorted(
        [p for p in prev_dir.glob("*.png") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
    )
    total = sum(p.stat().st_size for p in all_files)
    while total > MAX_PREVIEW_CACHE_BYTES and len(all_files) > 1:
        old = all_files.pop(0)
        total -= old.stat().st_size
        old.unlink(missing_ok=True)
        evicted.append(old.name)

    return {"evicted": evicted, "remaining_bytes": total}


def verify_input_checksums(project_id: str, root: Path | None = None) -> dict[str, Any]:
    """Verify SHA-256 checksums of all copied input files in projects/<id>/inputs/manifest.json."""
    pdir = project_dir(project_id, root)
    manifest_path = pdir / "inputs" / "manifest.json"
    if not manifest_path.exists():
        return {"ok": True, "checked": 0, "mismatches": []}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mismatches = []
    checked = 0
    for entry in manifest.get("files", []):
        fpath = pdir / "inputs" / entry["stored_name"]
        checked += 1
        if not fpath.exists():
            mismatches.append({"file": entry["stored_name"], "error": "missing"})
            continue
        actual = sha256_file(fpath)
        if actual != entry["sha256"]:
            mismatches.append({
                "file": entry["stored_name"],
                "expected": entry["sha256"],
                "actual": actual,
            })
    return {"ok": len(mismatches) == 0, "checked": checked, "mismatches": mismatches}
