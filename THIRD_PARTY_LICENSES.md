# Third-Party Licenses & Notices

InteriorStudio bundles or downloads the following open-source components:

## Bundled in Repository
- **Three.js (r169)** (`viewer/vendor/three.module.min.js`, `GLTFLoader.js`, `BufferGeometryUtils.js`)
  - License: **MIT License**
  - Copyright © 2010–2024 three.js authors
  - Source: https://github.com/mrdoob/three.js

## Downloaded Locally at Setup Time (`install.py`, not committed to Git)
- **Blender 4.2 LTS** (`runtime/blender/`)
  - License: **GNU General Public License v3.0 (GPL-3.0)**
  - Invoked as an external standalone command-line process (`blender --background`).
  - Source: https://www.blender.org/
- **Poly Haven 2K HDRI & PBR Starter Maps** (`library/assets/`)
  - Assets: `kloofendal_48d_partly_cloudy_puresky` (2K HDRI), `rough_linen` (2K), `painted_plaster_wall` (2K), `marble_01` (2K).
  - License: **CC0 1.0 Universal (Public Domain)**
  - Source: https://polyhaven.com/
- **Python Dependencies** (`requirements.txt`)
  - `Pillow` (HPND), `NumPy` (BSD-3-Clause), `jsonschema` (MIT), `psutil` (BSD-3-Clause), `PyMuPDF` (AGPL-3.0 / commercial), optional `mitsuba` / `drjit` (BSD-3-Clause).
