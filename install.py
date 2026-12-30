"""
Cross-platform installer for InteriorStudio Agent Skill (Windows / macOS / Linux).

Usage:
  python install.py                # Full setup: .venv + Blender 4.2 LTS + CC0 HDRI/PBR + demo project
  python install.py --no-demo      # Skip creating the sample demo_apartment project
  python install.py --skip-blender # Skip portable Blender download (if installing manually)
  python install.py --skip-assets  # Skip downloading starter CC0 HDRI/PBR maps from Poly Haven
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BLENDER_VER = "4.2.23"
BLENDER_URLS = {
    "Windows": f"https://download.blender.org/release/Blender4.2/blender-{BLENDER_VER}-windows-x64.zip",
    "Linux": f"https://download.blender.org/release/Blender4.2/blender-{BLENDER_VER}-linux-x64.tar.xz",
}


def venv_python() -> Path:
    if platform.system() == "Windows":
        return ROOT / ".venv" / "Scripts" / "python.exe"
    return ROOT / ".venv" / "bin" / "python"


def setup_venv(skip_mitsuba: bool = False) -> Path:
    vpy = venv_python()
    if not vpy.exists():
        print("[1/4] Creating isolated Python virtual environment (.venv)...")
        subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv")], check=True)
    else:
        print("[1/4] Using existing .venv")

    core_pkgs = [
        "pillow>=10.0.0",
        "numpy>=1.26.0",
        "jsonschema>=4.20.0",
        "psutil>=5.9.0",
        "pymupdf>=1.24.0",
    ]
    print("      Installing core Python packages...")
    subprocess.run([str(vpy), "-m", "pip", "install", "--upgrade", "pip"], check=False)
    subprocess.run([str(vpy), "-m", "pip", "install", *core_pkgs], check=True)

    if not skip_mitsuba:
        print("      Installing optional Mitsuba 3 fallback renderer (skipped cleanly if unsupported on this platform)...")
        res = subprocess.run([str(vpy), "-m", "pip", "install", "mitsuba>=3.5.0"], check=False)
        if res.returncode != 0:
            print("      Note: Mitsuba 3 wheel unavailable for this Python/OS; Blender Cycles CPU will be used as primary renderer.")
    return vpy


def find_existing_blender() -> str | None:
    sys.path.insert(0, str(ROOT))
    from tools.engines.blender_engine import find_blender_executable
    return find_blender_executable(ROOT)


def download_file(url: str, dst: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "InteriorStudio-Installer/1.0"})
    with urllib.request.urlopen(req, timeout=180) as resp, dst.open("wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total > 0:
                pct = min(100, int(done * 100 / total))
                print(f"\r      Downloading {dst.name}: {pct}% ({done / 1e6:.1f}/{total / 1e6:.1f} MB)", end="", flush=True)
    print()


def setup_blender() -> None:
    existing = find_existing_blender()
    if existing:
        print(f"[2/4] Found Blender: {existing}")
        return

    os_name = platform.system()
    if os_name not in BLENDER_URLS:
        print("[2/4] Blender not found on macOS. Install via Homebrew or blender.org:")
        print("      brew install --cask blender")
        return

    url = BLENDER_URLS[os_name]
    print(f"[2/4] Downloading portable Blender {BLENDER_VER} LTS for {os_name}...")
    runtime_dir = ROOT / "runtime"
    blender_dir = runtime_dir / "blender"
    runtime_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="interior_blender_") as tmp:
        tmp_path = Path(tmp)
        arc = tmp_path / url.rsplit("/", 1)[-1]
        download_file(url, arc)
        print("      Extracting portable Blender into runtime/blender/ ...")
        ext_dir = tmp_path / "extracted"
        ext_dir.mkdir()
        if arc.suffix == ".zip":
            with zipfile.ZipFile(arc, "r") as zf:
                zf.extractall(ext_dir)
        else:
            with tarfile.open(arc, "r:xz") as tf:
                tf.extractall(ext_dir)
        subdirs = [p for p in ext_dir.iterdir() if p.is_dir()]
        src_root = subdirs[0] if len(subdirs) == 1 else ext_dir
        if blender_dir.exists():
            shutil.rmtree(blender_dir)
        shutil.move(str(src_root), str(blender_dir))
    print(f"      Portable Blender ready at: {blender_dir}")


def _fetch_polyhaven_json(asset_slug: str) -> dict:
    url = f"https://api.polyhaven.com/files/{asset_slug}"
    req = urllib.request.Request(url, headers={"User-Agent": "InteriorStudio-Installer/1.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def setup_starter_cc0_assets(vpy: Path) -> None:
    print("[3/4] Checking starter CC0 daylight HDRI & PBR textures (Poly Haven CC0)...")
    cards_dir = ROOT / "library" / "cards"
    needed = [
        ("hdri_daylight_sky_2k", "hdri", "kloofendal_48d_partly_cloudy_puresky", ["hdri", "2k", "hdr"]),
        ("pbr_linen_normal_2k", "pbr_map", "rough_linen", ["nor_gl", "2k", "jpg"]),
        ("pbr_linen_roughness_2k", "pbr_map", "rough_linen", ["Rough", "2k", "jpg"]),
        ("pbr_plaster_normal_2k", "pbr_map", "painted_plaster_wall", ["nor_gl", "2k", "jpg"]),
        ("pbr_plaster_roughness_2k", "pbr_map", "painted_plaster_wall", ["Rough", "2k", "jpg"]),
        ("pbr_stone_albedo_2k", "pbr_map", "marble_01", ["Diffuse", "2k", "jpg"]),
        ("pbr_stone_normal_2k", "pbr_map", "marble_01", ["nor_gl", "2k", "jpg"]),
        ("pbr_stone_roughness_2k", "pbr_map", "marble_01", ["Rough", "2k", "jpg"]),
    ]
    missing = [item for item in needed if not (cards_dir / f"{item[0]}.json").exists()]
    if not missing:
        print("      All starter CC0 assets already installed.")
        return

    cache_meta: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="interior_cc0_") as tmp:
        tmp_dir = Path(tmp)
        ingest_batch = []
        for aid, cat, slug, path_keys in missing:
            try:
                if slug not in cache_meta:
                    cache_meta[slug] = _fetch_polyhaven_json(slug)
                node = cache_meta[slug]
                for k in path_keys:
                    node = node[k]
                dl_url = node["url"]
                fname = dl_url.rsplit("/", 1)[-1]
                local_f = tmp_dir / fname
                download_file(dl_url, local_f)
                ingest_batch.append((str(local_f), aid, cat, {"source": f"Poly Haven CC0 ({slug})", "license": "CC0 1.0 Universal"}))
            except Exception as exc:
                print(f"      Warning: could not fetch {aid} ({exc}); procedural fallback will be used.")

        if ingest_batch:
            script = (
                "import json, sys; from pathlib import Path; "
                f"sys.path.insert(0, {str(ROOT)!r}); "
                "from tools.core.storage import ingest_asset_file, rebuild_catalog_db; "
                f"root = Path({str(ROOT)!r}); "
                f"batch = {json.dumps(ingest_batch)}; "
                "[ingest_asset_file(Path(p), aid, cat, meta, root) for p, aid, cat, meta in batch]; "
                "print(json.dumps(rebuild_catalog_db(root)))"
            )
            subprocess.run([str(vpy), "-c", script], check=True)


def setup_demo_project(vpy: Path) -> None:
    demo_state = ROOT / "projects" / "demo_apartment" / "state" / "state.json"
    if demo_state.exists():
        print("[4/4] Demo project `demo_apartment` already exists.")
        return
    print("[4/4] Initializing sample `demo_apartment` project...")
    subprocess.run([str(vpy), str(ROOT / "tools" / "init_demo_project.py")], check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Install InteriorStudio Agent Skill runtime & starter assets.")
    ap.add_argument("--no-demo", action="store_true", help="Do not create the sample demo_apartment project")
    ap.add_argument("--skip-blender", action="store_true", help="Do not download portable Blender 4.2 LTS")
    ap.add_argument("--skip-assets", action="store_true", help="Do not download starter CC0 HDRI/PBR maps")
    ap.add_argument("--skip-mitsuba", action="store_true", help="Skip optional Mitsuba 3 fallback renderer")
    args = ap.parse_args()

    vpy = setup_venv(skip_mitsuba=args.skip_mitsuba)
    if not args.skip_blender:
        setup_blender()
    else:
        print("[2/4] Skipped Blender download (--skip-blender)")

    if not args.skip_assets:
        setup_starter_cc0_assets(vpy)
    else:
        print("[3/4] Skipped starter CC0 assets (--skip-assets)")

    if not args.no_demo:
        setup_demo_project(vpy)
    else:
        print("[4/4] Skipped demo project (--no-demo)")

    # Make bash launcher executable on Unix
    bash_launcher = ROOT / "interior"
    if platform.system() != "Windows" and bash_launcher.exists():
        bash_launcher.chmod(0o755)

    print("\nInteriorStudio setup complete! Try:")
    if platform.system() == "Windows":
        print(r"  .\interior.cmd doctor")
        print(r"  .\interior.cmd view --port 8765")
    else:
        print("  ./interior doctor")
        print("  ./interior view --port 8765")


if __name__ == "__main__":
    main()
