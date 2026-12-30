"""
Optional Variant 3 AI editorial polish stage (`interior polish`).
Takes a geometrically accurate 3D render from Blender Cycles (or Mitsuba) and enhances
photorealistic light softness, fabric micro-folds, and magazine-grade atmosphere
while strictly locking layout, tile/wood patterns, furniture positions, and colors.

NEVER replaces strict 3D before/after comparisons — saved strictly as a separate
presentation image (`previews/polish_*.png` or `approved/`).
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..core.paths import get_studio_root, project_dir, rel_posix

STYLE_PROMPTS = {
    "warm_daylight": (
        "Photorealistic architectural interior photography of this EXACT room. "
        "STRICTLY PRESERVE 100% of the camera angle, wall geometry, doorway positions, window mullions, "
        "diagonal floor wood planks, diagonal octagon floor tile pattern, furniture placement, sofa color, "
        "kitchen cabinet colors, oak/white upper cabinets, black cylindrical hood, two black cone pendant lights, "
        "white doors with black horizontal groove, and burgundy hallway wall. "
        "Do NOT add, remove, move, or recolor any major furniture or architectural elements. "
        "ONLY enhance realism: natural soft morning daylight streaming from the window, soft global illumination, "
        "gentle realistic fabric creases on the sofa cushions and linen curtains, natural oak grain sheen, "
        "subtle matte ceramic tile reflections, crisp anti-aliased shadows, editorial interior photography shot on 24mm lens."
    ),
    "evening_cozy": (
        "Photorealistic architectural interior photography of this EXACT room at warm cozy dusk. "
        "STRICTLY PRESERVE 100% of the camera angle, architecture, floor tile/wood split, furniture positions, and colors. "
        "Do NOT add, remove, move, or recolor furniture. "
        "Enhance warm 3000K glow from the two black pendant lights over the peninsula and recessed ceiling spots, "
        "cool twilight blue outside the window, realistic soft fabric texture on sofa and stools, warm reflections on oak floor."
    ),
    "editorial": (
        "Architectural Digest style photorealistic interior photo of this EXACT room. "
        "STRICTLY PRESERVE 100% of the geometry, camera framing, floor layout, furniture positions, and exact material colors. "
        "Enhance micro-details only: natural fabric texture and subtle cushion softness, ultra-clean studio architectural daylight, "
        "soft contact shadows, realistic wood grain and matte porcelain reflections, crisp professional photography."
    ),
}


def build_polish_prompt(room: dict[str, Any], camera_id: str, style: str = "warm_daylight") -> str:
    base = STYLE_PROMPTS.get(style, STYLE_PROMPTS["warm_daylight"])
    cam = room["cameras"].get(camera_id, {})
    sofa = next((o for o in room.get("objects", []) if o["id"] == "sofa_01"), None)
    sofa_note = ""
    if sofa:
        uph_id = sofa["materials"].get("upholstery", "")
        uph_name = room["materials"].get(uph_id, {}).get("name", uph_id)
        sofa_note = f" Keep sofa upholstery strictly matching: {uph_name}."
    return f"{base} Camera context: {cam.get('name', camera_id)}.{sofa_note}"


def polish_render_image(
    project_id: str,
    room: dict[str, Any],
    camera_id: str,
    source_image_rel: str,
    style: str = "warm_daylight",
    provider: str = "auto",
    root: Path | None = None,
) -> dict[str, Any]:
    """
    Run optional AI editorial polish on an existing verified 3D render.
    Supports Gemini Image API (`GEMINI_API_KEY` env var) or returns a clean,
    reproducible polish request bundle (`prompt + source_image`) for chat-hosted image tools
    when running fully offline without an API key.
    """
    base = (root or get_studio_root()).resolve()
    pdir = project_dir(project_id, base)
    src_path = (base / source_image_rel).resolve()
    if not src_path.exists():
        raise FileNotFoundError(f"Source 3D render not found: {source_image_rel}")

    prompt = build_polish_prompt(room, camera_id, style)
    out_dir = pdir / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"polish_{room['room_id']}_{camera_id}_r{room['revision']}_{style}.png"

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if provider in ("auto", "gemini") and api_key:
        model = os.environ.get("INTERIOR_POLISH_MODEL", "gemini-2.5-flash-image")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        img_b64 = base64.b64encode(src_path.read_bytes()).decode("ascii")
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": "image/png", "data": img_b64}},
                    ]
                }
            ],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            for cand in body.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        out_path.write_bytes(base64.b64decode(inline["data"]))
                        return {
                            "ok": True,
                            "mode": "api_completed",
                            "provider": f"gemini:{model}",
                            "style": style,
                            "source_3d_image": source_image_rel,
                            "polished_image": rel_posix(out_path, base),
                            "disclaimer_ru": "Презентационный AI-финиш поверх точной 3D-сцены; для рабочих правок используется 3D-оригинал.",
                        }
            return {
                "ok": False,
                "mode": "api_no_image",
                "error": "API response contained no image part.",
                "source_3d_image": source_image_rel,
                "prompt": prompt,
            }
        except urllib.error.URLError as exc:
            return {
                "ok": False,
                "mode": "api_error",
                "error": str(exc),
                "source_3d_image": source_image_rel,
                "prompt": prompt,
            }

    # Offline / chat-agent mode: return exact source 3D image + strict geometry-lock prompt
    # so the chat agent can invoke its built-in image editor (e.g., Nano Banana) or inform user clearly.
    req_bundle_path = out_dir / f"polish_request_{room['room_id']}_{camera_id}_r{room['revision']}_{style}.json"
    bundle = {
        "source_3d_image": source_image_rel,
        "target_output_path": rel_posix(out_path, base),
        "style": style,
        "prompt": prompt,
        "note": "Set GEMINI_API_KEY for direct CLI execution, or pass source_3d_image + prompt to the chat agent's image generator.",
    }
    req_bundle_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "mode": "prepared_for_agent",
        "provider": "offline_request_bundle",
        "style": style,
        "source_3d_image": source_image_rel,
        "target_output_path": rel_posix(out_path, base),
        "request_bundle_path": rel_posix(req_bundle_path, base),
        "prompt": prompt,
        "disclaimer_ru": "Ключ GEMINI_API_KEY не задан — подготовлен строгий пакет запроса для журнального финиша через встроенный генератор чата.",
    }
