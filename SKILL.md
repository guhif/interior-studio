---
name: interior-studio
description: >-
  Local offline 3D interior visualization, floor-plan prototyping, interactive WebGL 3D walkthrough,
  and photorealistic Blender Cycles + OpenImageDenoise rendering workflow. Use when creating,
  editing, inspecting, or photorealistically rendering interior rooms from architectural floor
  plans (PDF/images/measurements), swapping furniture/materials via Before/After comparisons,
  launching a local 3D walkthrough, or running staged draft-to-final ArchViz renders.
---

# InteriorStudio — Universal Interior Design & 3D Visualization Skill

Build accurate, millimeter-precise 3D interiors from floor plans and concept boards, walk through
them interactively in an offline Three.js 3D viewer (`http://127.0.0.1:8765/`), and render
photorealistic images with portable **Blender 4.2 LTS (Cycles CPU + OpenImageDenoise)**.

Read [`references/workflow_stages.md`](references/workflow_stages.md) for the full Russian dialogue
templates, communication rules, and stage checklists.

---

## 0. First-Run Environment Check (Behind the Scenes)

Locate the skill root directory (`<SKILL_DIR>`, the folder containing this `SKILL.md`).
Use the platform launcher inside `<SKILL_DIR>`:
- **Windows:** `.\interior.cmd <command>` (or `.\interior.ps1 <command>`)
- **macOS / Linux:** `./interior <command>`

Before running a render or walkthrough on a fresh machine:
1. Run `interior doctor`.
2. If `.venv` or Blender 4.x is missing, offer to run the cross-platform installer:
   ```bash
   python install.py --with-demo
   ```
   `install.py` creates `.venv`, installs Python packages, locates system Blender 4.x (or downloads
   portable Blender 4.2 LTS into `runtime/blender/`), fetches CC0 2K sky HDRI & basic PBR maps from
   Poly Haven, and builds `library/catalog.sqlite`.
3. Optionally set `INTERIOR_PROJECTS_DIR=/path/to/projects` if the user wants project folders stored
   outside the skill directory.

---

## 1. Mandatory 4-Stage Workflow (Strictly Enforced)

Always speak to the designer/user in plain, friendly language (no internal CLI/JSON jargon unless
asked), wait for confirmation before making edits, and explicitly state which stage the project is
currently in after every milestone:

### Stage 1 — Fast Layout Draft (No New Downloads)
- Build a new room using **only built-in parametric presets and already-present local assets**
  — do **not** download new 3D models from the internet yet.
- Render fast drafts (`--quality fast`) and tell the user clearly:
  *«Сейчас это черновой вариант с упрощённой геометрией и черновым освещением — проверяем стены, проходы, габариты и расстановку мебели»*.
- Offer the **interactive 3D walkthrough** (`http://127.0.0.1:8765/`) and clearly propose the next
  step (moving to Stage 2 to pick photorealistic 3D models & 2K PBR textures).

### Stage 2 — Asset & Texture Selection (Visual Approval in Chat)
- Search free/CC0/royalty-free 3D models (`.glb`) and 2K PBR texture sets (albedo + normal + roughness).
- **Never download and install new assets silently.** Show screenshots of all candidates directly in
  chat before installing:
  - If your host supports inline HTML widgets (`<agent-embed>`), display an interactive visual
    screenshot gallery.
  - Otherwise (terminal/IDE agents such as Claude Code, OpenCode, Codex), generate labeled PNG
    contact sheets and attach/display them directly in chat.
- Install only what the user approves.

### Stage 3 — Photorealistic Assembly, Optional Custom Model Refinement & Live 3D Walkthrough
- Always search for ready-made 3D models closely matching the user's references first, then install
  approved `.glb` models and 2K PBR textures (`normal_asset_id`, `roughness_asset_id`), export the
  optimized WebGL `.glb` (`interior view --export-only --force`), and render `--quality fast`
  previews of every camera.
- **Additional optional question when no exact ready-made model exists online:** if a key furniture
  piece has no near-exact ready-made 3D asset, explicitly ask whether the user wants the agent to
  refine/modify the closest 3D model in Blender to match the reference *(always note in parentheses
  that this takes extra time and is completely optional — only if they want near-100% likeness to
  the reference)*.
- Visually inspect every rendered image to verify model orientation, scale, and lighting before
  presenting results (including Before/After comparisons when upgrading from Stage 1).
- Tell the user we are now at Stage 3 and offer targeted tweaks (via chat, manual 3D editing, or
  3D walkthrough selection/cameras) or moving to Stage 4.

### Stage 4 — Final High-Quality Render (`hq`) & Optional Editorial Polish
- **ONLY at Stage 4 (before final `hq` rendering — never on earlier drafts):**
  1. Run `interior cameras` to include all built-in AND custom viewpoints saved in the 3D walkthrough
     (`custom_view_1`, `custom_view_2`, ...). Render `--quality fast` previews for any camera that
     does not have a preview yet.
  2. Display **every available scene visually in chat with clear numbering (`№1`, `№2`, `№3`, ...)**
     and ask: **which numbered scenes to keep for the final render** (so the user can reply quickly
     with just numbers, e.g. `1, 3, 4, 6, 7`).
- Render only the chosen scenes with `--quality hq` (or `--quality draft` if requested), copy them
  to `projects/<project_id>/approved/final_renders/` with numbered filenames, and **explicitly tell
  the user the exact folder path and file links where all final renders were saved**.
- Optionally offer editorial presentation polish (`interior polish`) only when requested, strictly
  following the **Agent-Aware Polish Routing Rule**:
  - **Agents with built-in image editing** *(e.g. Antigravity, Codex)*: try the built-in image
    editor first with the exact 3D render and a strict 1:1 geometry/content-lock prompt. If the
    built-in editor is unavailable, rate-limited, or returns a capacity error (`503`), ask the user
    whether they want to provide `GEMINI_API_KEY` for direct API execution OR receive the exact
    strict prompt + reference 3D PNG path to run manually in Gemini / Nano Banana.
  - **Agents without built-in image generation** *(e.g. Claude Code, DeepSeek, terminal agents)*:
    if `GEMINI_API_KEY` is already set, run `interior polish` via API; otherwise **immediately**
    ask the user whether they want to set `GEMINI_API_KEY` OR receive the ready-to-paste strict
    prompt + 3D reference file path to run manually.
  - **Proactive Before/After Curtain-Slider Comparison ("WOW" check):** after polished renders are
    produced (either automatically or uploaded back by the user after manual polish), **always
    proactively offer an interactive draggable Before/After curtain-slider comparison (`3D Cycles`
    vs `Polish`)** directly in chat (or a local standalone HTML slider / side-by-side PNG when the
    host does not support inline HTML embeds) so the user immediately sees the visual leap while
    verifying 1:1 geometry fidelity.

---

## 2. Interactive 3D Walkthrough & "Smart Note" Bridge

- Start the local offline walkthrough server in the background:
  ```bash
  interior view --no-browser --port 8765
  ```
- Give the user a 1-click launch experience right in chat:
  - If inline HTML widgets are supported: embed a compact launch button opening `http://127.0.0.1:8765/`.
  - In all environments: always include the direct clickable link `http://127.0.0.1:8765/`.
- Whenever the user says *"look at what I selected in 3D"* or *"use my saved viewpoints"*:
  1. Run `interior selection` and `interior cameras`.
  2. Describe the selected object/slot or custom camera in plain words and confirm before editing.
  3. Render exact user angles with `--camera selection` or `--camera custom_view_N`.

---

## 3. Core CLI Commands

| Command | Purpose |
|---|---|
| `interior doctor` | Verify Python, Blender/Mitsuba, disk space, catalog, and input checksums |
| `interior status` | Show active project, room, camera, revision, pending draft, and conflicts |
| `interior projects` / `interior use <id>` | List projects or switch active project (live-reloads open 3D viewer) |
| `interior inspect --room <id>` | Low-token room summary (`--object-id`, `--category`, `--material-id`, `--draft`) |
| `interior cameras` / `interior selection` | List built-in + custom 3D viewpoints / read 3D walkthrough selection |
| `interior preview --camera <id> --quality fast\|draft\|hq` | Render or return cached Cycles+OIDN image (`--draft`, `--force`) |
| `interior propose --patch <file.json> --base <rev>` | Validate & stage declarative JSON patch (`schemas/patch.schema.json`) |
| `interior validate [--draft]` | Schema, asset, geometry, overlap/floating, and approval-gate checks |
| `interior compare --camera <id>` | Locked-camera/light/exposure Before/After comparison for pending draft |
| `interior commit` / `interior discard` / `interior undo` | Atomic save (3-version history), discard draft, or rollback |
| `interior view [--no-browser] [--port 8765] [--export-only]` | Export tagged `.glb` and serve offline Three.js walkthrough |
| `interior polish --camera <id> --style warm_daylight\|evening_cozy\|editorial` | Optional presentation finish on top of exact 3D render |
| `interior catalog [--query Q] [--rebuild]` | Search or rebuild local SQLite asset index from `library/cards/` |
| `interior pack` | Build clean portable project archive without `.venv`/runtime/caches |

## 4. Safety & Accuracy Rules

- Never set `approval_status = "approved"` while `interior validate` reports open conflicts or
  unconfirmed dimensions.
- Never leak architectural title blocks or client addresses into cloud chats — use locally cropped
  or redacted overlays (`interior overlay`).
- Apply edits via declarative JSON patches (`propose` → `validate --draft` → `compare` → wait for
  approval → `commit` / `discard`) so geometry stays millimeter-accurate and rollback-safe.
