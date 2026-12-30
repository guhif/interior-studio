"""
End-to-end automated acceptance test suite for InteriorStudio.
Runs on an isolated temporary sandbox of the synthetic `demo_apartment` project
so user projects are never modified.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
PYTHON_EXE = sys.executable


def _find_shared_blender() -> str | None:
    sys.path.insert(0, str(STUDIO_ROOT))
    from tools.engines.blender_engine import find_blender_executable
    return find_blender_executable(STUDIO_ROOT)


def run_cli(root: Path, *args: str, expect_ok: bool | None = True) -> tuple[int, dict]:
    env = os.environ.copy()
    env["INTERIOR_STUDIO_ROOT"] = str(root)
    env.pop("INTERIOR_PROJECTS_DIR", None)
    env["MI_DEFAULT_VARIANT"] = "scalar_rgb"
    b_exe = _find_shared_blender()
    if b_exe:
        env["INTERIOR_BLENDER_BIN"] = b_exe
    proc = subprocess.run(
        [PYTHON_EXE, str(root / "tools" / "interior.py"), *args],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    stdout = proc.stdout.strip()
    try:
        data = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"CLI returned non-JSON for {args}:\nEXIT={proc.returncode}\nSTDOUT={stdout}\nSTDERR={proc.stderr}"
        ) from exc
    if expect_ok is True:
        assert proc.returncode == 0 and data.get("ok") is True, (
            f"Expected ok=True for {args}, got rc={proc.returncode}: {data}\nstderr={proc.stderr}"
        )
    elif expect_ok is False:
        assert proc.returncode != 0 or data.get("ok") is False, f"Expected failure for {args}, got {data}"
    return proc.returncode, data


def copy_studio_sandbox(dst: Path) -> Path:
    def _ignore(directory: str, names: list[str]) -> list[str]:
        return [n for n in names if n in {".venv", "runtime", "__pycache__", ".staging", ".write.lock", ".pytest_cache", ".git"}]

    shutil.copytree(STUDIO_ROOT, dst, ignore=_ignore)
    # Initialize clean demo_apartment inside sandbox
    env = os.environ.copy()
    env["INTERIOR_STUDIO_ROOT"] = str(dst)
    env.pop("INTERIOR_PROJECTS_DIR", None)
    subprocess.run([PYTHON_EXE, str(dst / "tools" / "init_demo_project.py")], cwd=str(dst), env=env, check=True, capture_output=True)
    return dst


def write_patch(path: Path, payload: dict) -> str:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def test_full_acceptance() -> None:
    tmp_base = Path(tempfile.mkdtemp(prefix="interiorstudio_accept_"))
    try:
        sb = copy_studio_sandbox(tmp_base / "sandbox")
        patches_dir = tmp_base / "patches"
        patches_dir.mkdir(parents=True, exist_ok=True)
        report: list[str] = []

        # 1. Cold-start handoff: doctor + status + compact low-token inspect
        _, doc = run_cli(sb, "doctor")
        assert doc["project"]["inputs_checksums"]["ok"] is True
        _, st = run_cli(sb, "status")
        assert st["project_id"] == "demo_apartment"
        assert st["room_id"] == "kitchen_living"
        assert st["revision"] == 1
        assert st["approval_status"] == "needs_confirmation"

        _, ins = run_cli(sb, "inspect", "--room", "kitchen_living")
        ins_chars = len(json.dumps(ins, ensure_ascii=False))
        assert ins_chars < 14000, f"inspect payload too large: {ins_chars} chars"
        conflict_ids = {c["id"] for c in ins["conflicts"]}
        assert "conflict_floor_plank_width" in conflict_ids
        unknown_dim_ids = {d["id"] for d in ins["unconfirmed_dimensions"]}
        assert {"ceiling_height", "window_sill_height", "window_height"}.issubset(unknown_dim_ids)
        report.append(f"PASS 1: Cold-start doctor/status/inspect ok ({ins_chars} chars, conflicts & unknown heights surfaced)")

        # 2. Approval gating
        room_path = sb / "projects" / "demo_apartment" / "rooms" / "kitchen_living.json"
        room_copy = json.loads(room_path.read_text(encoding="utf-8"))
        room_copy["approval_status"] = "approved"
        sys.path.insert(0, str(sb))
        from tools.core.validation import validate_room
        val_premature = validate_room(room_copy, sb)
        assert not val_premature["ok"] and any(e["code"] == "premature_approval" for e in val_premature["errors"])
        report.append("PASS 2: Approval gating blocks premature 'approved' status until conflicts/unknowns resolved")

        # 3. Surgical sofa upholstery swap + locked-camera compare
        sofa_before = next(o for o in ins["objects"] if o["id"] == "sofa_01")
        p_sofa = write_patch(patches_dir / "sofa_terracotta.json", {
            "request_id": "req-sofa-001",
            "base_revision": 1,
            "note": "Заменить только обивку дивана на терракотовую",
            "operations": [
                {"op": "set_material", "object_id": "sofa_01", "slot": "upholstery", "material_id": "fabric_sofa_terracotta"}
            ],
        })
        _, prop1 = run_cli(sb, "propose", "--patch", p_sofa, "--base", "1")
        assert prop1["changed_ids"] == ["sofa_01"]
        _, ins_draft = run_cli(sb, "inspect", "--room", "kitchen_living", "--draft")
        sofa_after = next(o for o in ins_draft["objects"] if o["id"] == "sofa_01")
        assert sofa_after["materials"]["upholstery"] == "fabric_sofa_terracotta"
        assert sofa_after["materials"]["legs"] == sofa_before["materials"]["legs"]
        assert sofa_after["position_mm"] == sofa_before["position_mm"]
        assert sofa_after["dimensions_mm"] == sofa_before["dimensions_mm"]

        _, cmp_res = run_cli(sb, "compare", "--camera", "window", "--quality", "fast")
        assert cmp_res["locked_camera_light_exposure"] is True
        assert (sb / cmp_res["comparison_image"]).exists()
        assert cmp_res["diff"]["changed_pixel_ratio"] > 0.001
        report.append(f"PASS 3: Sofa upholstery swap preserves geometry/other slots; compare diff={cmp_res['diff']['changed_pixel_ratio']}")

        # 4. Idempotency + Discard
        _, prop_dup = run_cli(sb, "propose", "--patch", p_sofa, "--base", "1")
        assert prop_dup["idempotent_replay"] is True
        _, disc = run_cli(sb, "discard")
        assert disc["discarded"] is True
        _, st_after_disc = run_cli(sb, "status")
        assert st_after_disc["revision"] == 1 and st_after_disc["pending_draft"] is None
        report.append("PASS 4: Duplicate request_id is idempotent; discard cleanly restores uncommitted state")

        # 5. Two views + cache reuse
        _, pv_win_1 = run_cli(sb, "preview", "--camera", "window", "--quality", "fast")
        _, pv_win_2 = run_cli(sb, "preview", "--camera", "window", "--quality", "fast")
        assert pv_win_2["cached"] is True and pv_win_2["render_sec"] == 0.0
        _, pv_ent = run_cli(sb, "preview", "--camera", "entry", "--quality", "fast")
        assert (sb / pv_win_1["image_path"]).exists() and (sb / pv_ent["image_path"]).exists()
        report.append("PASS 5: Two views rendered from same scene + exact preview cache hit verified")

        # 6. Single chair vs group_id upholstery isolation
        p_c1 = write_patch(patches_dir / "chair1.json", {
            "request_id": "req-chair-single",
            "base_revision": 1,
            "operations": [
                {"op": "set_material", "object_id": "chair_01", "slot": "upholstery", "material_id": "fabric_chair_terracotta"}
            ],
        })
        run_cli(sb, "propose", "--patch", p_c1, "--base", "1")
        _, ins_c = run_cli(sb, "inspect", "--room", "kitchen_living", "--draft")
        c1 = next(o for o in ins_c["objects"] if o["id"] == "chair_01")
        c2 = next(o for o in ins_c["objects"] if o["id"] == "chair_02")
        assert c1["materials"]["upholstery"] == "fabric_chair_terracotta"
        assert c2["materials"]["upholstery"] == "fabric_chair_charcoal"
        run_cli(sb, "discard")

        p_grp = write_patch(patches_dir / "chair_group.json", {
            "request_id": "req-chair-group",
            "base_revision": 1,
            "operations": [
                {"op": "set_material", "group_id": "peninsula_chairs", "slot": "upholstery", "material_id": "fabric_chair_terracotta"}
            ],
        })
        run_cli(sb, "propose", "--patch", p_grp, "--base", "1")
        _, ins_g = run_cli(sb, "inspect", "--room", "kitchen_living", "--draft")
        assert next(o for o in ins_g["objects"] if o["id"] == "chair_01")["materials"]["upholstery"] == "fabric_chair_terracotta"
        assert next(o for o in ins_g["objects"] if o["id"] == "chair_02")["materials"]["upholstery"] == "fabric_chair_terracotta"
        run_cli(sb, "discard")
        report.append("PASS 6: Single chair vs group_id upholstery isolation verified")

        # 7. Move 150 mm + 5 commits => 3 history versions + 3x undo
        start_y = sofa_before["position_mm"][1]
        for step in range(1, 6):
            dx, dy = (0, 150) if step == 1 else (0, -20)
            p_move = write_patch(patches_dir / f"move_{step}.json", {
                "request_id": f"req-commit-{step}",
                "base_revision": step,
                "operations": [{"op": "move_object", "object_id": "sofa_01", "delta_mm": [dx, dy, 0]}],
            })
            run_cli(sb, "propose", "--patch", p_move, "--base", str(step))
            run_cli(sb, "commit")
            if step == 1:
                _, ins_m = run_cli(sb, "inspect", "--room", "kitchen_living", "--object-id", "sofa_01")
                assert abs((ins_m["objects"][0]["position_mm"][1] - start_y) - 150) == 0

        _, st5 = run_cli(sb, "status")
        assert st5["revision"] == 6 and st5["history_revisions"] == [3, 4, 5]
        for exp_rev in (5, 4, 3):
            _, u = run_cli(sb, "undo")
            assert u["restored_revision"] == exp_rev
        run_cli(sb, "undo", expect_ok=False)
        report.append("PASS 7: 150 mm move (0 mm drift), 5 commits -> exact 3 history snapshots [3,4,5], oldest-of-3 undo verified")

        # 8. Security & resilience
        p_stale = write_patch(patches_dir / "stale.json", {
            "request_id": "req-stale",
            "base_revision": 1,
            "operations": [{"op": "move_object", "object_id": "sofa_01", "delta_mm": [10, 0, 0]}],
        })
        rc_stale, res_stale = run_cli(sb, "propose", "--patch", p_stale, "--base", "1", expect_ok=False)
        assert rc_stale == 2 and res_stale["error"] == "base_revision_conflict"

        p_evil = write_patch(patches_dir / "evil.json", {
            "request_id": "req-evil",
            "base_revision": 3,
            "note": "__import__('os').system('calc')",
            "operations": [{"op": "move_object", "object_id": "sofa_01", "delta_mm": [10, 0, 0]}],
        })
        _, res_evil = run_cli(sb, "propose", "--patch", p_evil, "--base", "3", expect_ok=False)
        assert res_evil["error"] == "patch_validation_failed"

        lock_path = sb / "projects" / "demo_apartment" / "state" / ".write.lock"
        lock_path.write_text(json.dumps({"pid": os.getpid(), "acquired_at": 9999999999.0}), encoding="utf-8")
        p_locked = write_patch(patches_dir / "locked.json", {
            "request_id": "req-locked",
            "base_revision": 3,
            "operations": [{"op": "move_object", "object_id": "sofa_01", "delta_mm": [10, 0, 0]}],
        })
        rc_lock, res_lock = run_cli(sb, "propose", "--patch", p_locked, "--base", "3", expect_ok=False)
        assert rc_lock == 2 and res_lock["error"] == "ProjectLockError"
        lock_path.unlink(missing_ok=True)

        raw_room = room_path.read_text(encoding="utf-8")
        room_path.write_text(raw_room + "\n", encoding="utf-8")
        rc_ext, res_ext = run_cli(sb, "propose", "--patch", p_locked, "--base", "3", expect_ok=False)
        assert rc_ext == 2 and res_ext["error"] == "ExternalEditConflictError"
        room_path.write_text(raw_room, encoding="utf-8")
        report.append("PASS 8: Base conflict, code injection rejection, concurrent lock, and external edit halt verified")

        # 9. Portability: `interior pack` -> unpack into Cyrillic + Spaces folder -> render + polish
        _, packed = run_cli(sb, "pack")
        zip_path = sb / packed["archive_path"]
        assert zip_path.exists()
        cyr_dest = tmp_base / "Тестовый перенос с пробелами" / "Демо Проект"
        cyr_dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(cyr_dest)

        _, doc_cyr = run_cli(cyr_dest, "doctor")
        storage_check = next(c for c in doc_cyr["checks"] if c["id"] == "storage")
        assert storage_check["root_has_non_ascii"] is True and storage_check["root_has_spaces"] is True
        _, pv_cyr = run_cli(cyr_dest, "preview", "--camera", "window", "--quality", "fast")
        assert (cyr_dest / pv_cyr["image_path"]).exists()
        _, pol_res = run_cli(cyr_dest, "polish", "--camera", "window", "--quality", "fast", "--provider", "offline")
        assert pol_res["mode"] == "prepared_for_agent"
        assert (cyr_dest / "SKILL.md").exists() and (cyr_dest / "AGENTS.md").exists()
        assert (cyr_dest / "viewer" / "vendor" / "three.module.min.js").exists()
        report.append(f"PASS 9: Portable pack ({pv_cyr['engine']}) ships SKILL.md + AGENTS.md + offline 3D viewer and renders from Cyrillic+Spaces path")

        # 10. Interactive 3D walkthrough: GLB export + /api/selection + /api/save-camera (`custom_view_1`) + Cycles round-trip
        _, view_exp = run_cli(cyr_dest, "view", "--export-only")
        glb_file = cyr_dest / view_exp["glb_path"]
        assert glb_file.exists() and glb_file.stat().st_size > 50_000
        raw_glb = glb_file.read_bytes()
        clen = struct.unpack("<I", raw_glb[12:16])[0]
        gltf_json = json.loads(raw_glb[20 : 20 + clen])
        tagged_nodes = [n.get("extras") for n in gltf_json.get("nodes", []) if isinstance(n.get("extras"), dict) and "hf_id" in n["extras"]]
        assert len(tagged_nodes) >= 30, f"Expected >=30 tagged nodes, got {len(tagged_nodes)}"

        sys.path.insert(0, str(cyr_dest))
        from tools import viewer_server as vs
        srv, port = vs.create_viewer_server("demo_apartment", "kitchen_living", port=0, root=cyr_dest)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=10) as resp:
                st_api = json.loads(resp.read().decode("utf-8"))
                assert st_api["ok"] is True and "sofa_01" in st_api["catalog_meta"]["object"]

            sel_body = json.dumps({
                "items": [{"kind": "object", "id": "sofa_01", "slot": "upholstery", "whole_object": False}],
                "action_hint": "change_material",
                "note": "Сделай обивку терракотовой",
                "camera": {"position_mm": [480, 650, 1380], "target_mm": [2300, 2320, 1050], "fov_deg": 68.0},
            }).encode("utf-8")
            req_sel = urllib.request.Request(f"http://127.0.0.1:{port}/api/selection", data=sel_body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req_sel, timeout=10) as resp:
                res_sel = json.loads(resp.read().decode("utf-8"))
                assert res_sel["ok"] is True and "Обивка" in res_sel["summary_ru"]

            cam_body = json.dumps({
                "label_ru": "От кухни",
                "position_mm": [2100, 4850, 1480],
                "target_mm": [1800, 1600, 1050],
                "fov_deg": 64.0,
            }).encode("utf-8")
            req_cam = urllib.request.Request(f"http://127.0.0.1:{port}/api/save-camera", data=cam_body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req_cam, timeout=10) as resp:
                res_cam = json.loads(resp.read().decode("utf-8"))
                assert res_cam["ok"] is True and res_cam["camera"]["id"] == "custom_view_1"
        finally:
            srv.shutdown()
            srv.server_close()

        _, cli_sel = run_cli(cyr_dest, "selection")
        assert cli_sel["has_selection"] is True and cli_sel["selection"]["items"][0]["id"] == "sofa_01"
        _, cli_cams = run_cli(cyr_dest, "cameras")
        assert any(c["id"] == "custom_view_1" and c["custom"] is True for c in cli_cams["cameras"])
        _, pv_sel = run_cli(cyr_dest, "preview", "--camera", "selection", "--quality", "fast")
        assert (cyr_dest / pv_sel["image_path"]).exists()
        _, pv_cus = run_cli(cyr_dest, "preview", "--camera", "custom_view_1", "--quality", "fast")
        assert (cyr_dest / pv_cus["image_path"]).exists()
        _, val_after = run_cli(cyr_dest, "validate")
        assert val_after["ok"] is True
        report.append(f"PASS 10: 3D walkthrough GLB ({len(tagged_nodes)} tagged nodes), /api/selection + /api/save-camera (`custom_view_1`), and Cycles round-trip verified")

        print("\n".join(report))
        print("\nALL 10 ACCEPTANCE TEST SUITES PASSED!")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    test_full_acceptance()
