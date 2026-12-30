"""Declarative, surgical patch application with optimistic concurrency and diff reporting."""
from __future__ import annotations

import copy
from typing import Any


class PatchConflictError(RuntimeError):
    def __init__(self, message: str, diff_summary: dict[str, Any]):
        super().__init__(message)
        self.diff_summary = diff_summary


class PatchApplyError(ValueError):
    """Raised when a declarative operation references missing objects/materials."""


def apply_patch(room: dict[str, Any], patch: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Apply a validated declarative patch to a deep copy of `room`.
    Guarantees:
      - `set_material` modifies ONLY the specified slot on object_id or group_id,
        leaving coordinates, rotation, dimensions, shape_preset, asset_id, and other slots untouched.
      - `move_object` modifies ONLY `position_mm` in integer mm.
      - `base_revision` mismatch raises PatchConflictError with a concise diff summary.
    """
    current_rev = int(room["revision"])
    base_rev = int(patch["base_revision"])
    if base_rev != current_rev:
        raise PatchConflictError(
            f"Base revision mismatch: patch expects {base_rev}, current revision is {current_rev}",
            diff_summary={
                "expected_base_revision": base_rev,
                "actual_revision": current_rev,
                "delta_revisions": current_rev - base_rev,
                "current_approval_status": room.get("approval_status"),
                "object_ids": [o["id"] for o in room.get("objects", [])],
            },
        )

    draft = copy.deepcopy(room)
    objs_by_id = {o["id"]: o for o in draft["objects"]}
    walls_by_id = {w["id"]: w for w in draft["geometry"]["walls"]}
    zones_by_id = {z["id"]: z for z in draft["geometry"]["floor_zones"]}
    dims_by_id = {d["id"]: d for d in draft["dimensions_registry"]}
    conflicts_by_id = {c["id"]: c for c in draft["conflicts"]}

    changed_ids: list[str] = []
    changes_detail: list[dict[str, Any]] = []

    for idx, op_item in enumerate(patch["operations"]):
        op = op_item["op"]

        if op == "upsert_material":
            mat = copy.deepcopy(op_item["material"])
            mid = mat["id"]
            existed = mid in draft["materials"]
            draft["materials"][mid] = mat
            changed_ids.append(mid)
            changes_detail.append({"op": op, "material_id": mid, "created": not existed})

        elif op == "set_material":
            mid = op_item["material_id"]
            if mid not in draft["materials"]:
                raise PatchApplyError(f"Operation #{idx}: unknown material_id '{mid}'")
            slot = op_item["slot"]
            targets: list[dict[str, Any]] = []
            if "object_id" in op_item:
                oid = op_item["object_id"]
                if oid not in objs_by_id:
                    raise PatchApplyError(f"Operation #{idx}: unknown object_id '{oid}'")
                targets.append(objs_by_id[oid])
            elif "group_id" in op_item:
                gid = op_item["group_id"]
                targets = [o for o in draft["objects"] if o.get("group_id") == gid]
                if not targets:
                    raise PatchApplyError(f"Operation #{idx}: no objects in group_id '{gid}'")
            for target in targets:
                if slot not in target["materials"]:
                    raise PatchApplyError(
                        f"Operation #{idx}: object '{target['id']}' has no material slot '{slot}'. "
                        f"Available slots: {sorted(target['materials'].keys())}"
                    )
                old_mat = target["materials"][slot]
                target["materials"][slot] = mid
                changed_ids.append(target["id"])
                changes_detail.append({
                    "op": op,
                    "object_id": target["id"],
                    "slot": slot,
                    "from": old_mat,
                    "to": mid,
                })

        elif op == "move_object":
            oid = op_item["object_id"]
            if oid not in objs_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown object_id '{oid}'")
            target = objs_by_id[oid]
            old_pos = list(target["position_mm"])
            if "delta_mm" in op_item:
                dx, dy, dz = [int(v) for v in op_item["delta_mm"]]
                new_pos = [old_pos[0] + dx, old_pos[1] + dy, old_pos[2] + dz]
            else:
                new_pos = [int(v) for v in op_item["position_mm"]]
            target["position_mm"] = new_pos
            changed_ids.append(oid)
            changes_detail.append({"op": op, "object_id": oid, "from_mm": old_pos, "to_mm": new_pos})

        elif op == "rotate_object":
            oid = op_item["object_id"]
            if oid not in objs_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown object_id '{oid}'")
            target = objs_by_id[oid]
            old_z = float(target["rotation_deg"][2])
            if "delta_deg" in op_item:
                new_z = (old_z + float(op_item["delta_deg"])) % 360.0
            else:
                new_z = float(op_item["rotation_z_deg"]) % 360.0
            target["rotation_deg"][2] = round(new_z, 3)
            changed_ids.append(oid)
            changes_detail.append({"op": op, "object_id": oid, "from_deg": old_z, "to_deg": target["rotation_deg"][2]})

        elif op == "resize_object":
            oid = op_item["object_id"]
            if oid not in objs_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown object_id '{oid}'")
            target = objs_by_id[oid]
            old_dims = copy.deepcopy(target["dimensions_mm"])
            for k in ("width", "depth", "height"):
                if k in op_item["dimensions_mm"]:
                    target["dimensions_mm"][k] = int(op_item["dimensions_mm"][k])
            if "dimensions_status" in op_item:
                target["dimensions_status"] = op_item["dimensions_status"]
            changed_ids.append(oid)
            changes_detail.append({"op": op, "object_id": oid, "from_mm": old_dims, "to_mm": target["dimensions_mm"]})

        elif op == "add_object":
            new_obj = copy.deepcopy(op_item["object"])
            oid = new_obj["id"]
            if oid in objs_by_id:
                raise PatchApplyError(f"Operation #{idx}: object_id '{oid}' already exists")
            draft["objects"].append(new_obj)
            objs_by_id[oid] = new_obj
            changed_ids.append(oid)
            changes_detail.append({"op": op, "object_id": oid})

        elif op == "remove_object":
            oid = op_item["object_id"]
            if oid not in objs_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown object_id '{oid}'")
            draft["objects"] = [o for o in draft["objects"] if o["id"] != oid]
            del objs_by_id[oid]
            changed_ids.append(oid)
            changes_detail.append({"op": op, "object_id": oid})

        elif op == "set_floor_material":
            zid = op_item["zone_id"]
            mid = op_item["material_id"]
            if zid not in zones_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown zone_id '{zid}'")
            if mid not in draft["materials"]:
                raise PatchApplyError(f"Operation #{idx}: unknown material_id '{mid}'")
            z = zones_by_id[zid]
            old_mat = z["material_id"]
            z["material_id"] = mid
            if "direction_deg" in op_item:
                z["direction_deg"] = float(op_item["direction_deg"])
            if "origin_mm" in op_item:
                z["origin_mm"] = [int(v) for v in op_item["origin_mm"]]
            changed_ids.append(zid)
            changes_detail.append({"op": op, "zone_id": zid, "from": old_mat, "to": mid})

        elif op == "set_wall_material":
            wid = op_item["wall_id"]
            mid = op_item["material_id"]
            if wid not in walls_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown wall_id '{wid}'")
            if mid not in draft["materials"]:
                raise PatchApplyError(f"Operation #{idx}: unknown material_id '{mid}'")
            w = walls_by_id[wid]
            old_mat = w["finish_interior"]
            w["finish_interior"] = mid
            changed_ids.append(wid)
            changes_detail.append({"op": op, "wall_id": wid, "from": old_mat, "to": mid})

        elif op == "set_camera":
            cid = op_item["camera_id"]
            draft["cameras"][cid] = copy.deepcopy(op_item["camera"])
            changed_ids.append(cid)
            changes_detail.append({"op": op, "camera_id": cid})

        elif op == "update_dimension":
            did = op_item["dimension_id"]
            if did not in dims_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown dimension_id '{did}'")
            d = dims_by_id[did]
            old_v, old_s = d["value_mm"], d["status"]
            d["value_mm"] = int(op_item["value_mm"])
            d["status"] = op_item["status"]
            if "note" in op_item:
                d["note"] = op_item["note"]
            # Propagate ceiling height if updated
            if did == "ceiling_height":
                draft["geometry"]["ceiling_height_mm"] = int(op_item["value_mm"])
                draft["geometry"]["ceiling_height_status"] = op_item["status"]
                for w in draft["geometry"]["walls"]:
                    w["height_mm"] = int(op_item["value_mm"])
            changed_ids.append(did)
            changes_detail.append({"op": op, "dimension_id": did, "from": [old_v, old_s], "to": [d["value_mm"], d["status"]]})

        elif op == "resolve_conflict":
            cid = op_item["conflict_id"]
            if cid not in conflicts_by_id:
                raise PatchApplyError(f"Operation #{idx}: unknown conflict_id '{cid}'")
            c = conflicts_by_id[cid]
            c["status"] = "resolved"
            c["selected_for_draft"] = op_item["chosen_option"]
            if "note" in op_item:
                c["resolution_note"] = op_item["note"]
            changed_ids.append(cid)
            changes_detail.append({"op": op, "conflict_id": cid, "chosen": op_item["chosen_option"]})

        else:
            raise PatchApplyError(f"Unsupported operation '{op}'")

    # Keep draft revision at base_revision + 1 (not committed until `commit`)
    draft["revision"] = current_rev + 1
    # Unique order-preserving changed IDs
    dedup_ids = list(dict.fromkeys(changed_ids))
    return draft, {
        "request_id": patch["request_id"],
        "base_revision": base_rev,
        "draft_revision": draft["revision"],
        "changed_ids": dedup_ids,
        "changes": changes_detail,
    }
