"""
Initialize a clean, 100% synthetic `demo_apartment` sample project (`kitchen_living`, 24.4 m²)
with zero personal or third-party client data. Used for quickstart demos and acceptance tests.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from tools.core.paths import get_studio_root, project_dir
from tools.core.storage import (
    atomic_write_json,
    get_catalog_asset_map,
    rebuild_catalog_db,
    save_studio_config,
    sha256_file,
)
from tools.core.validation import validate_room


def build_demo_room() -> dict:
    ceiling_h = 2780
    # Open-plan kitchen-living room (3600 x 6800 mm with a subtle chamfered corner)
    polygon = [
        [0, 0],
        [3600, 0],
        [3600, 6800],
        [0, 6800],
    ]

    materials = {
        "wall_light_greige": {
            "id": "wall_light_greige",
            "name": "Светло-серая матовая штукатурка",
            "kind": "plaster",
            "base_color_hex": "#E6E3DC",
            "roughness": 0.84,
            "metallic": 0.0,
        },
        "ceiling_matte_white": {
            "id": "ceiling_matte_white",
            "name": "Белый матовый потолок",
            "kind": "paint",
            "base_color_hex": "#F4F4F1",
            "roughness": 0.88,
            "metallic": 0.0,
        },
        "floor_oak_natural": {
            "id": "floor_oak_natural",
            "name": "Инженерная доска Дуб Натур (150 мм)",
            "kind": "wood_plank",
            "base_color_hex": "#A98B68",
            "roughness": 0.44,
            "metallic": 0.0,
            "plank_width_mm": 150,
            "physical_size_mm": [900, 1200],
        },
        "floor_octagon_tile": {
            "id": "floor_octagon_tile",
            "name": "Керамогранит Октагон белый с чёрной вставкой (200×200 мм)",
            "kind": "tile_octagon",
            "base_color_hex": "#ECE9E2",
            "accent_color_hex": "#222428",
            "grout_color_hex": "#BEB9B0",
            "roughness": 0.36,
            "metallic": 0.0,
            "tile_size_mm": 200,
            "insert_size_mm": 46,
            "grout_width_mm": 2.2,
            "physical_size_mm": [200, 200],
        },
        "fabric_sofa_beige": {
            "id": "fabric_sofa_beige",
            "name": "Ткань рогожка тёпло-бежевая",
            "kind": "fabric",
            "base_color_hex": "#C8BEB0",
            "roughness": 0.90,
            "metallic": 0.0,
        },
        "fabric_sofa_terracotta": {
            "id": "fabric_sofa_terracotta",
            "name": "Велюр терракотовый (рыжий)",
            "kind": "fabric",
            "base_color_hex": "#B85C3A",
            "roughness": 0.84,
            "metallic": 0.0,
        },
        "fabric_pillow_olive": {
            "id": "fabric_pillow_olive",
            "name": "Подушки оливковый лён",
            "kind": "fabric",
            "base_color_hex": "#7D8468",
            "roughness": 0.90,
            "metallic": 0.0,
        },
        "fabric_chair_charcoal": {
            "id": "fabric_chair_charcoal",
            "name": "Обивка стульев графит",
            "kind": "fabric",
            "base_color_hex": "#3C3E44",
            "roughness": 0.88,
            "metallic": 0.0,
        },
        "fabric_chair_terracotta": {
            "id": "fabric_chair_terracotta",
            "name": "Обивка стульев терракота",
            "kind": "fabric",
            "base_color_hex": "#B85C3A",
            "roughness": 0.86,
            "metallic": 0.0,
        },
        "fabric_curtain_linen": {
            "id": "fabric_curtain_linen",
            "name": "Шторы натуральный светлый лён",
            "kind": "fabric",
            "base_color_hex": "#DDD7CC",
            "roughness": 0.92,
            "metallic": 0.0,
        },
        "wood_warm_oak": {
            "id": "wood_warm_oak",
            "name": "Шпон тёплый натуральный дуб",
            "kind": "wood_plank",
            "base_color_hex": "#B28E66",
            "roughness": 0.42,
            "metallic": 0.0,
        },
        "kitchen_matte_graphite": {
            "id": "kitchen_matte_graphite",
            "name": "Матовые фасады графитово-серые",
            "kind": "matte_laminate",
            "base_color_hex": "#45494F",
            "roughness": 0.34,
            "metallic": 0.0,
        },
        "stone_light_marble": {
            "id": "stone_light_marble",
            "name": "Светлый камень / мрамор столешницы",
            "kind": "stone",
            "base_color_hex": "#EAE7E0",
            "roughness": 0.24,
            "metallic": 0.0,
        },
        "metal_black": {
            "id": "metal_black",
            "name": "Чёрный матовый металл",
            "kind": "metal",
            "base_color_hex": "#1E2025",
            "roughness": 0.32,
            "metallic": 0.82,
        },
        "metal_brass": {
            "id": "metal_brass",
            "name": "Матовая латунь",
            "kind": "metal",
            "base_color_hex": "#C2A164",
            "roughness": 0.28,
            "metallic": 0.88,
        },
        "door_white_enamel": {
            "id": "door_white_enamel",
            "name": "Белая эмаль",
            "kind": "paint",
            "base_color_hex": "#F1F1ED",
            "roughness": 0.30,
            "metallic": 0.0,
        },
    }

    walls = [
        {
            "id": "wall_south_window",
            "name": "Южная наружная стена с окном (3600 мм)",
            "start_mm": [0, 0],
            "end_mm": [3600, 0],
            "thickness_mm": 350,
            "height_mm": ceiling_h,
            "kind": "exterior",
            "finish_interior": "wall_light_greige",
            "baseboard_material_id": "metal_black",
            "baseboard_height_mm": 60,
            "cornice_material_id": "ceiling_matte_white",
            "cornice_height_mm": 70,
            "status": "confirmed",
        },
        {
            "id": "wall_east_tv",
            "name": "Восточная стена (ТВ-зона и кухня, 6800 мм)",
            "start_mm": [3600, 0],
            "end_mm": [3600, 6800],
            "thickness_mm": 200,
            "height_mm": ceiling_h,
            "kind": "existing",
            "finish_interior": "wall_light_greige",
            "baseboard_material_id": "metal_black",
            "baseboard_height_mm": 60,
            "cornice_material_id": "ceiling_matte_white",
            "cornice_height_mm": 70,
            "status": "confirmed",
        },
        {
            "id": "wall_north_entry",
            "name": "Северная стена с входной дверью (3600 мм)",
            "start_mm": [3600, 6800],
            "end_mm": [0, 6800],
            "thickness_mm": 200,
            "height_mm": ceiling_h,
            "kind": "existing",
            "finish_interior": "wall_light_greige",
            "baseboard_material_id": "metal_black",
            "baseboard_height_mm": 60,
            "cornice_material_id": "ceiling_matte_white",
            "cornice_height_mm": 70,
            "status": "confirmed",
        },
        {
            "id": "wall_west_sofa",
            "name": "Западная стена (зона дивана, 6800 мм)",
            "start_mm": [0, 6800],
            "end_mm": [0, 0],
            "thickness_mm": 200,
            "height_mm": ceiling_h,
            "kind": "existing",
            "finish_interior": "wall_light_greige",
            "baseboard_material_id": "metal_black",
            "baseboard_height_mm": 60,
            "cornice_material_id": "ceiling_matte_white",
            "cornice_height_mm": 70,
            "status": "confirmed",
        },
    ]

    openings = [
        {
            "id": "win_living_01",
            "name": "Окно в гостиной (2000×1650 мм)",
            "wall_id": "wall_south_window",
            "kind": "window",
            "offset_from_start_mm": 800,
            "width_mm": 2000,
            "height_mm": 1650,
            "sill_height_mm": 820,
            "frame_material_id": "metal_black",
            "panel_material_id": "door_white_enamel",
            "status": "approximate",
        },
        {
            "id": "door_entry_01",
            "name": "Входная межкомнатная дверь (850×2100 мм)",
            "wall_id": "wall_north_entry",
            "kind": "door",
            "offset_from_start_mm": 2300,
            "width_mm": 850,
            "height_mm": 2100,
            "sill_height_mm": 0,
            "frame_material_id": "metal_black",
            "panel_material_id": "door_white_enamel",
            "swing_dir": "inward_left",
            "status": "confirmed",
        },
    ]

    floor_zones = [
        {
            "id": "zone_wood_living",
            "name": "Зона гостиной (инженерная доска)",
            "polygon_mm": [[0, 0], [3600, 0], [3600, 3800], [0, 3800]],
            "material_id": "floor_oak_natural",
            "origin_mm": [0, 0],
            "direction_deg": 0.0,
            "z_offset_mm": 0,
            "status": "confirmed",
        },
        {
            "id": "zone_tile_kitchen",
            "name": "Зона кухни и прихожей (керамогранит октагон)",
            "polygon_mm": [[0, 3800], [3600, 3800], [3600, 6800], [0, 6800]],
            "material_id": "floor_octagon_tile",
            "origin_mm": [0, 3800],
            "direction_deg": 0.0,
            "z_offset_mm": 0,
            "status": "confirmed",
        },
    ]

    objects = [
        {
            "id": "sofa_01",
            "name": "Диван в гостиной (2200×950 мм)",
            "category": "sofa",
            "group_id": "living_seating",
            "asset_id": "sofa_modern_2200",
            "shape_preset": "sofa_modern",
            "fidelity": "parametric_proxy",
            "position_mm": [520, 2100, 0],
            "rotation_deg": [0, 0, -90],
            "dimensions_mm": {"width": 2200, "depth": 950, "height": 840},
            "dimensions_status": "confirmed",
            "materials": {
                "upholstery": "fabric_sofa_beige",
                "pillows": "fabric_pillow_olive",
                "legs": "metal_black",
                "frame": "metal_black",
            },
        },
        {
            "id": "coffee_table_01",
            "name": "Журнальный столик (Ø720 мм)",
            "category": "table",
            "group_id": "living_tables",
            "asset_id": "coffee_table_round_720",
            "shape_preset": "round_coffee_table",
            "fidelity": "parametric_proxy",
            "position_mm": [1620, 2100, 0],
            "rotation_deg": [0, 0, 0],
            "dimensions_mm": {"width": 720, "depth": 720, "height": 440},
            "dimensions_status": "approximate",
            "materials": {"top": "wood_warm_oak", "legs": "metal_black", "frame": "metal_black"},
        },
        {
            "id": "tv_console_01",
            "name": "Тумба под ТВ дубовая с латунными ручками (1800×420 мм)",
            "category": "furniture",
            "group_id": "living_storage",
            "asset_id": "tv_console_1800",
            "shape_preset": "tv_console",
            "fidelity": "parametric_proxy",
            "position_mm": [3360, 2100, 0],
            "rotation_deg": [0, 0, 90],
            "dimensions_mm": {"width": 1800, "depth": 420, "height": 540},
            "dimensions_status": "confirmed",
            "materials": {
                "front": "wood_warm_oak",
                "top": "wood_warm_oak",
                "legs": "metal_black",
                "hardware": "metal_brass",
            },
        },
        {
            "id": "tv_screen_01",
            "name": "Телевизор на стене (55 дюймов)",
            "category": "appliance_wall",
            "group_id": "living_media",
            "asset_id": "tv_55",
            "shape_preset": "tv_screen",
            "fidelity": "parametric_proxy",
            "position_mm": [3560, 2100, 1080],
            "rotation_deg": [0, 0, 90],
            "dimensions_mm": {"width": 1240, "depth": 45, "height": 720},
            "dimensions_status": "approximate",
            "materials": {"frame": "metal_black", "screen": "metal_black"},
        },
        {
            "id": "kitchen_peninsula_01",
            "name": "Кухонный полуостров (1500×680 мм)",
            "category": "kitchen",
            "group_id": "kitchen_block",
            "asset_id": "kitchen_peninsula_1500",
            "shape_preset": "kitchen_peninsula",
            "fidelity": "parametric_proxy",
            "position_mm": [2830, 4120, 0],
            "rotation_deg": [0, 0, 180],
            "dimensions_mm": {"width": 1500, "depth": 680, "height": 880},
            "dimensions_status": "confirmed",
            "materials": {
                "front": "kitchen_matte_graphite",
                "countertop": "stone_light_marble",
                "frame": "metal_black",
            },
        },
        {
            "id": "chair_01",
            "name": "Полубарный стул 1 у полуострова",
            "category": "chair",
            "group_id": "peninsula_chairs",
            "asset_id": "chair_dining_01",
            "shape_preset": "chair_dining",
            "fidelity": "parametric_proxy",
            "position_mm": [2500, 3480, 0],
            "rotation_deg": [0, 0, 180],
            "dimensions_mm": {"width": 480, "depth": 500, "height": 860},
            "dimensions_status": "approximate",
            "materials": {"upholstery": "fabric_chair_charcoal", "legs": "metal_black", "frame": "metal_black"},
        },
        {
            "id": "chair_02",
            "name": "Полубарный стул 2 у полуострова",
            "category": "chair",
            "group_id": "peninsula_chairs",
            "asset_id": "chair_dining_01",
            "shape_preset": "chair_dining",
            "fidelity": "parametric_proxy",
            "position_mm": [3140, 3480, 0],
            "rotation_deg": [0, 0, 180],
            "dimensions_mm": {"width": 480, "depth": 500, "height": 860},
            "dimensions_status": "approximate",
            "materials": {"upholstery": "fabric_chair_charcoal", "legs": "metal_black", "frame": "metal_black"},
        },
        {
            "id": "kitchen_sink_run_01",
            "name": "Линейная кухня с мойкой и верхними шкафами (2200×620 мм)",
            "category": "kitchen",
            "group_id": "kitchen_block",
            "asset_id": "kitchen_sink_2200",
            "shape_preset": "kitchen_sink_run",
            "fidelity": "parametric_proxy",
            "position_mm": [3280, 5580, 0],
            "rotation_deg": [0, 0, 90],
            "dimensions_mm": {"width": 2200, "depth": 620, "height": 2380},
            "dimensions_status": "confirmed",
            "materials": {
                "front": "kitchen_matte_graphite",
                "upper_front": "door_white_enamel",
                "upper_oak": "wood_warm_oak",
                "countertop": "stone_light_marble",
                "backsplash": "stone_light_marble",
                "hardware": "metal_black",
                "frame": "kitchen_matte_graphite",
            },
        },
        {
            "id": "pendant_01",
            "name": "Подвесной светильник над полуостровом",
            "category": "lighting",
            "group_id": "kitchen_lights",
            "asset_id": "pendant_lamp_01",
            "shape_preset": "pendant_light",
            "fidelity": "parametric_proxy",
            "position_mm": [2830, 4120, 1780],
            "rotation_deg": [0, 0, 0],
            "dimensions_mm": {"width": 280, "depth": 280, "height": 1000},
            "dimensions_status": "approximate",
            "materials": {"shade": "metal_black", "frame": "metal_brass"},
        },
    ]

    lights = [
        {
            "id": "window_daylight",
            "kind": "area",
            "position_mm": [1800, -450, 1650],
            "target_mm": [1800, 3200, 1100],
            "size_mm": [2000, 1600],
            "color_hex": "#DCEBFF",
            "intensity": 2.0,
        },
        {
            "id": "living_spot_1",
            "kind": "point",
            "position_mm": [1800, 2100, 2720],
            "color_hex": "#FFF4E2",
            "intensity": 1.0,
        },
        {
            "id": "kitchen_pendant_light",
            "kind": "point",
            "position_mm": [2830, 4120, 1760],
            "color_hex": "#FFE7C2",
            "intensity": 1.15,
        },
        {
            "id": "corridor_spot_1",
            "kind": "point",
            "position_mm": [1400, 5800, 2720],
            "color_hex": "#FFF3DF",
            "intensity": 1.05,
        },
    ]

    cameras = {
        "window": {
            "id": "window",
            "name": "От окна: гостиная, диван, полуостров и кухня",
            "position_mm": [480, 520, 1460],
            "target_mm": [2350, 3650, 1120],
            "fov_deg": 72.0,
            "exposure": 1.0,
            "resolution": [1080, 720],
        },
        "entry": {
            "id": "entry",
            "name": "От входа: вид через кухню на гостиную и окно",
            "position_mm": [1050, 6250, 1480],
            "target_mm": [1950, 1850, 1140],
            "fov_deg": 72.0,
            "exposure": 1.0,
            "resolution": [1080, 720],
        },
    }

    dimensions_registry = [
        {"id": "room_width", "label": "Ширина кухни-гостиной", "value_mm": 3600, "status": "confirmed", "source_file": "synthetic_demo_plan"},
        {"id": "room_length", "label": "Длина кухни-гостиной", "value_mm": 6800, "status": "confirmed", "source_file": "synthetic_demo_plan"},
        {"id": "ceiling_height", "label": "Высота потолка (условно 2780 мм)", "value_mm": 2780, "status": "unknown", "source_file": "synthetic_demo_plan"},
        {"id": "window_sill_height", "label": "Высота подоконника (условно 820 мм)", "value_mm": 820, "status": "unknown", "source_file": "synthetic_demo_plan"},
        {"id": "window_height", "label": "Высота оконного проёма (условно 1650 мм)", "value_mm": 1650, "status": "unknown", "source_file": "synthetic_demo_plan"},
    ]

    conflicts = [
        {
            "id": "conflict_floor_plank_width",
            "topic": "Ширина инженерной доски: 145 мм vs 150 мм",
            "status": "open",
            "options": [
                {"label": "150 мм (для черновика)", "value": "150", "source": "Демо-спецификация"},
                {"label": "145 мм", "value": "145", "source": "Демо-каталог"},
            ],
            "selected_for_draft": "150 мм (для черновика)",
            "question_ru": "Уточните ширину доски: 145 мм или 150 мм?",
        },
        {
            "id": "conflict_ceiling_height_spec",
            "topic": "Точная чистовая высота потолка после отделки",
            "status": "open",
            "options": [
                {"label": "2780 мм (ориентировочно)", "value": "2780", "source": "Демо-черновик"},
                {"label": "Указать фактическую высоту", "value": "custom", "source": "Замеры на объекте"},
            ],
            "selected_for_draft": "2780 мм (ориентировочно)",
            "question_ru": "Подтвердите точную высоту чистового потолка.",
        },
    ]

    return {
        "schema_version": "1.0.0",
        "project_id": "demo_apartment",
        "room_id": "kitchen_living",
        "name": "Демо-квартира · Кухня-гостиная (24,5 м²)",
        "revision": 1,
        "approval_status": "needs_confirmation",
        "units": "mm",
        "coordinate_system": {
            "up": "+Z",
            "handedness": "right",
            "angles": "deg",
            "origin_mm": [0, 0, 0],
            "finished_floor_z_mm": 0,
            "datum_note": "X=0: западная стена; Y=0: южная стена с окном; +Y ко входу; Z=0: чистый пол.",
            "gltf_transform": {"scale_to_meters": 0.001, "axis_map": "x=x, y=z, z=-y"},
        },
        "dimensions_registry": dimensions_registry,
        "conflicts": conflicts,
        "geometry": {
            "ceiling_height_mm": ceiling_h,
            "ceiling_height_status": "unknown",
            "slab_thickness_mm": 200,
            "polygon_mm": polygon,
            "walls": walls,
            "openings": openings,
            "floor_zones": floor_zones,
            "ceiling_material_id": "ceiling_matte_white",
        },
        "materials": materials,
        "objects": objects,
        "lights": lights,
        "cameras": cameras,
    }


def main() -> None:
    root = get_studio_root()
    pdir = project_dir("demo_apartment", root)
    for sub in ("inputs", "rooms", "shared", "state", "engine", "history", "previews", "approved"):
        (pdir / sub).mkdir(parents=True, exist_ok=True)

    rebuild_catalog_db(root)
    room = build_demo_room()
    room_path = pdir / "rooms" / "kitchen_living.json"
    atomic_write_json(room_path, room)

    manifest = {
        "project_id": "demo_apartment",
        "imported_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_mode": "synthetic_demo",
        "files": [],
    }
    atomic_write_json(pdir / "inputs" / "manifest.json", manifest)

    val = validate_room(room, root, get_catalog_asset_map(root))
    if not val["ok"]:
        print("VALIDATION FAILED:", json.dumps(val["errors"], ensure_ascii=False, indent=2))
        sys.exit(1)

    state = {
        "project_id": "demo_apartment",
        "active_room": "kitchen_living",
        "active_camera": "window",
        "current_revision": 1,
        "pending_draft": None,
        "room_hashes": {"kitchen_living": sha256_file(room_path)},
        "committed_requests": {},
    }
    atomic_write_json(pdir / "state" / "state.json", state)
    (pdir / "PROJECT.md").write_text(
        "# Демо-проект: Кухня-гостиная (`demo_apartment`)\n\n"
        "- **Комната:** `kitchen_living` (24,5 м², потолок условно 2780 мм)\n"
        "- **Камеры:** `window` (от окна), `entry` (от входа)\n"
        "- **Назначение:** демонстрация полного 4-этапного цикла InteriorStudio и автотестов.\n",
        encoding="utf-8",
    )
    save_studio_config({"active_project": "demo_apartment", "engine": "blender"}, root)
    print(json.dumps({"ok": True, "project_id": "demo_apartment", "room_id": "kitchen_living", "validation": val["summary"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
