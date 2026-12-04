# STEP-to-Assembly

Convert any STEP (`.stp`/`.step`) 3D CAD assembly file into an interactive 3D assembly viewer and a vector A3 landscape PDF assembly instruction manual (with BOM, sub-assembly sheets, collision-checked explode arrows, and visible-surface callout labels).

## Quick Start (No Terminal Required)

### 1. One-Time Setup
- **Windows**: Double-click `setup.bat` (creates `.venv`, installs Python/CadQuery/FastAPI/Playwright dependencies, builds the frontend, and installs the Electron desktop wrapper).
- **macOS / Linux**:
  ```bash
  chmod +x setup.sh start.sh
  ./setup.sh
  ```
- **Pinned Lockfile Note**: `backend/requirements.lock` is generated from Windows (Python 3.11). On macOS or Linux, install from `backend/requirements.txt` and regenerate `backend/requirements.lock` (`pip freeze > backend/requirements.lock`) on that platform.

### 2. Launch the Application
- **Windows**: Double-click `start.bat` (launches the Electron desktop window automatically and shuts down the Python backend on close; falls back to browser at `http://127.0.0.1:8000` if Electron is not installed).
- **macOS / Linux**: Run `./start.sh`.

### 3. Build Portable Desktop Executable (`.exe`)
```bash
cd desktop
npm run dist
```
Outputs the portable Windows executable in `desktop/dist/` (`mac` `.dmg` and `linux` `.AppImage` are also configured in `desktop/package.json`).

## Exporting PDFs & 3D Views
1. Click **Load Sample** (`MD3400-1-V2.STEP`) or **Upload** a `.step`/`.stp` file.
2. Optionally edit steps in the left sidebar (drag part chips between steps, reorder, split/merge, rename, edit notes, or change per-part install directions) and click **Save**.
3. Click **Export PDF** in the top bar:
   - Choose **All Sheets**, **Current Step**, or **Page Range** (e.g. `1-5, 19`).
   - Choose the output folder (defaults to `output/`) and filename (`<ModelName>_Assembly_Steps.pdf`).
   - Click **Generate PDF** (runs asynchronously with a live progress bar).
   - Use **3D PNG** or **3D HTML** in the same dialog to export the current camera view as a PNG or a standalone offline interactive 3D HTML file (`<ModelName>_3D_Interactive.html`).

## Running Tests
```bash
python -m pytest tests -v
```

## Known Limitations & 3D PDF Compatibility
- **3D PDF Viewer Support**:
  - **Full interactive 3D (rotate, pan, zoom, model tree, preset Step 1..N views)**: **Adobe Acrobat** and **Adobe Acrobat Reader** (free). If 3D content is blocked by default, click **"Options → Trust this document always"** in the yellow security bar, or enable **Edit → Preferences → 3D & Multimedia → Enable playing of 3D content**.
  - **Poster-only viewers**: Chrome, Microsoft Edge, Firefox, macOS Preview, and `pdf.js` do **not** implement ISO 32000-1 U3D 3D annotations; they display the static poster image and notice. Use the companion `<ModelName>_3D_Interactive.html` saved in the same folder for browser-based interactive 3D.
- Large STEP files (40+ MB with dense perforated sheet metal) take several minutes on first import in OpenCascade `STEPCAFControl_Reader`; subsequent loads are instant via `cache/<file_hash>/`.
- Collision checking uses swept-ray AABB intersection on sampled surface points rather than full B-Rep swept solids, which is fast for 1,000+ parts but assumes convex-like clearance envelopes.
