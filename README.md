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


## Project Files (`.asmproj`) & Projects Dashboard

### `.asmproj` Bundle Format
`.asmproj` files are ZIP archives stored with atomic temp-write, `.bak` backup rotation, `.lock` advisory locking, and periodic autosave recovery (`cache/autosave/<project_id>.recovery.asmproj`):

- `manifest.json`: `format_version`, `app_version`, `project_id` (UUID), `name`, `description`, `tags`, `notes`, `author`, `created_at`, `modified_at`, `save_count`, `source_model` (`filename`, `sha256`, `file_hash`, `size_bytes`, `embed_mode`: `"embedded" | "linked"`, `linked_path`).
- `project.json`: `steps`, `recorded_sequence`, `locks`, `named_variants`, `role_overrides`, `settings` (`ProjectSettings` with `up_axis`, `language`, `autosave_interval_sec`, `trash_retention_days`, `embed_step_default`, `export_options`), `library_overrides`, `user_data`. Parts are matched by `(part_no, instance_path)` across STEP updates.
- `ui_state.json`: `selected_step`, `camera`, `filters`, `search_text`, `panel_layout`.
- `thumbnail.png` (optional) and `source/<filename>` (when embedded).

### Projects Index API (`cache/projects_index.db`)
SQLite + SQLAlchemy index (`backend/app/projects_index.py`), fully rebuildable from `.asmproj` files via `POST /api/projects/rescan`:

- `GET /api/projects` — filter by `state` (`New|Edited|Exported|Needs review|Missing|Archived`), `search`, `sort_by`, `include_trashed`.
- `GET /api/projects/summary` — counts (`total_projects`, `edited_today`, `needing_review`, `total_exports`, `storage_bytes`) and `recent_activity`.
- `GET /api/projects/{project_id}` — full project metadata, export history (`is_outdated`), and activity log.
- `PATCH /api/projects/{project_id}` — rename, update `tags`/`notes`, archive/unarchive.
- `POST /api/projects/{project_id}/trash` | `/restore` | `DELETE /api/projects/{project_id}?delete_exports=false`.
- `POST /api/asmproj/save` | `/open` | `/close` | `/autosave` | `GET /api/asmproj/export-bundle` | `POST /api/asmproj/import-bundle`.

## Per-Step Configuration & Single-Step PDF Export
- **Single Source of Truth (`step_id`)**: Every assembly step has a persistent UUID `step_id` stored in `.asmproj`. The step list, timeline, Step Settings panel, 3D preview, and PDF exporter all read by `step_id` so reordering or editing steps never desyncs views.
- **Step Settings Panel**: Selecting a step opens its settings (`ID <short> / Step N of M`) with Undo/Redo, non-blocking warnings, `Reset to automatic`, `Copy settings...`, and `Apply to all steps`:
  - **Content**: Editable title and notes (`Edited` vs `Auto` badge), part order, add/remove parts.
  - **Parts & Explode**: Explode factor, auto-spacing, per-part install direction (`+X/-X/+Y/-Y/+Z/-Z` or `Custom`), model-relative travel distance, and `Move with parent`.
  - **Display**: Previous parts (`Grey` | `Transparent` | `Hidden`), base part visibility toggle, new parts colour, arrows, labels/style, and edge lines.
  - **Camera**: Isometric quadrants, `Lock camera across steps`, `Auto-fit`, and `Save current view for this step`.
  - **Sheet**: Toggle parts table, notes, legend, title block; `DRAFT` / `PRELIMINARY` / `None` stamp; selectable table columns; `A3`/`A4` `Landscape`/`Portrait`; view zoom; and `Position in sequence` vs `Standalone (1 OF 1)` numbering.
- **Single-Step & Batch PDF Export**: Available from each step card, the Step Settings panel, `File → Export This Step to PDF...`, or `Ctrl+E`:
  - Live sheet preview matching the exported PDF, warnings, and settings summary.
  - Scope: `This Step`, `Selected Steps`, `Page Range`, or `All Steps` (`Combined PDF` or `Separate PDF per step` named `<Model>_Step<NN>_<StepTitle>.pdf` with collision handling).
  - Optional extras: `PNG`, `SVG`, and `Step BOM CSV`, plus background progress/cancel, render caching by step content hash, and outdated-export detection.
