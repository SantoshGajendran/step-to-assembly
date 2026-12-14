# STEP-to-Assembly Project Restructuring Plan

This document outlines the proposed restructuring of the `step-to-assembly` backend, frontend, tests, and workspace layout to eliminate monolithic files, establish clear domain boundaries, and use consistent naming.

---

## 1. Current Structural Pain Points

### Backend (`backend/app/`)
- **God API / Orchestration file:** `backend/app/main.py` (**3,639 lines**) mixes FastAPI app setup, Pydantic request schemas, file/path security checks, cache pruning, subprocess job orchestration, variant/revision logic, BOM import preview, and all HTTP routes.
- **Oversized domain modules:**
  - `backend/app/sequencing/repair.py` (**1,929 lines**) combines manual sequence validation, feasibility triage, single-part path checking, and multi-pass auto-repair.
  - `backend/app/simulator.py` (**1,722 lines**) combines low-level mesh/triangle intersection math, physics/gravity/fastener/tool-cone checks, prefix caching, and simulation report persistence.
  - `backend/app/sequencing/core.py` (**1,602 lines**) mixes geometry/raycast primitives, solver caches, constants/enums, and effort/coverage metrics.
  - `backend/app/pdf_exporter.py` (**1,226 lines**) combines sheet planning, Playwright PDF/PNG rendering, interactive offline 3D HTML generation, and CSV/XLSX BOM export.
  - `backend/app/models.py` (**670 lines**) holds every domain schema in one file, while endpoint-specific `*Request` models live inline in `main.py`.
- **Inconsistent top-level layout:** Flat modules (`step_parser.py`, `tessellator.py`, `pdf3d_exporter.py`, `u3d_writer.py`, `project_migration.py`, `job_manager.py`, `part_classifier.py`, `decision_logger.py`, `sequence_scorer.py`) sit alongside nested packages (`sequencing/`, `i18n/`) and a compatibility facade (`sequence_engine.py`).

### Frontend (`frontend/src/`)
- **God component:** `frontend/src/App.tsx` (**4,113 lines**) contains ~50+ `useState` hooks, raw `fetch()` calls, keyboard shortcuts, layout resizing, modal state, recording/playback orchestration, and large inline JSX blocks.
- **Oversized components:**
  - `StepEditorPanel.tsx` (**1,551 lines**)
  - `CadViewer.tsx` (**1,432 lines**)
  - `ExportPdfModal.tsx` (**1,085 lines**)
- **Flat `components/` directory:** 24 unrelated files (modals, stage panels, timeline bars, 3D viewer, HUD, assembly tree) sit together with only one subdirectory (`recording/`).
- **No API client layer:** `fetch()` calls and request payloads are scattered across `App.tsx` and hooks.
- **Monolithic types:** `frontend/src/types.ts` (**615 lines**) mixes CAD, project, sequencing, simulation, and export types.

### Root & Tests
- Root contains stray generated artifact `build_out.txt` and `log.md`.
- `tests/` contains 38+ test files named after milestones/PRs/phases (`test_m1_*`, `test_pr1_*`, `test_phase0_*`, `test_c1_*`, `test_stage0_*`, `test_v1_*`) rather than functional domains.

---

## 2. Proposed Backend Structure (`backend/app/`)

Keep `uvicorn app.main:app --app-dir backend` as the ASGI entrypoint so `start.bat`, `start.sh`, and `desktop/main.js` continue working without disruption.

```text
backend/
  requirements.txt
  requirements.lock
  app/
    main.py                     # Slim FastAPI app factory: lifespan, CORS, exception handlers, router & static mounts
    core/
      __init__.py
      config.py                 # Env vars & paths (ROOT_DIR, CACHE_DIR, SAMPLES_DIR, OUTPUT_DIR, FRONTEND_DIST, THREE_DIR)
      security.py               # Hash validation, filename/path sanitization, approved export roots, _app_created_paths
      jobs.py                   # JobManager + job locks, pruning, cancellation, stop-use-best state
      browser.py                # Moved from browser_utils.py
    schemas/
      __init__.py
      common.py                 # BoundingBox, UpAxisChoice, QualityTier, atomic_write_text, shared types
      cad.py                    # AssemblyNode, JointSpec, ModelChecks, WorkerParseOutput, ImportResult
      sequencing.py             # AssemblyStep, StepPart, PrecedenceEdge, SequenceConstraint, MountingTree, RunSpec, requests
      project.py                # ProjectFile, ProjectDraft, ProjectSettings, ProjectSummary, BuildVariant, requests
      simulation.py             # SimulationReport, SimulationBadge, SimulationStepReport, requests
      export.py                 # ExportReadinessReport, PdfExportRequest, Pdf3dExportRequest, LiveExportStateRequest
    api/
      __init__.py               # Aggregates APIRouter modules under /api
      health.py                 # /api/health, /api/open-path, /api/settings/reset-scorer-weights
      projects.py               # Upload, import-sample, recent projects, open/thumb/delete/restore, draft, orient, reset
      variants.py               # Build variants CRUD & compare, subassembly-structure, hardware-clusters, logo
      revisions.py              # revision-diff, revision-carryover, .stepasm bundle export/import
      sequencing.py             # validate-sequence, auto-fix, check-path, auto-record, autofill, base-suggestion, mounting-tree, directions
      simulation.py             # simulate, simulate-job, simulation-badge, simulation-report, approve-sequence
      export.py                 # readiness, sheet-plan, sheet-spec, pdf-job, pdf3d-job, 3d-estimate, interactive-html, pdf, pngs, bom.csv/xlsx
      bom.py                    # bom-import-preview, bom-import-preview-file
      ml.py                     # /api/ml/decisions/*, log-decision
      jobs.py                   # /api/jobs/{job_id}, cancel, stop-use-best, auto-record-meta, cache mesh/thumb routes
    cad/
      __init__.py
      step_parser.py            # Moved from step_parser.py
      parse_worker.py           # Subprocess worker entrypoint + _run_parse_subprocess wrapper
      tessellator.py            # Moved from tessellator.py
      model_checks.py           # Moved from model_checks.py
      subassemblies.py          # Moved from subassemblies.py
    projects/
      __init__.py
      store.py                  # Project loading/saving, hydration, staging promotion, cache disk pruning
      summaries.py              # ProjectSummary builder & draft backup rotation
      migration.py              # Moved from project_migration.py
      variants.py               # Variant effective settings, compare, persistence helpers
      revisions.py              # Revision carryover & .stepasm bundle import/export helpers
    sequencing/
      __init__.py               # Public sequencing API
      constants.py              # Split from core.py: tiers, roles, axis vectors, strategy labels, regexes
      geometry.py               # Split from core.py: AABB, ray/mesh intersectors, contact graph, enclosure sets, solver context cache
      classifiers.py            # Role, fastener, and joint classification
      dag.py                    # Support/trap/blocking DAG & constraint application
      mounting_tree.py          # Mounting tree builder & solver
      step_builder.py           # Step partitioning, coalescing, collision splitting, materialization
      replay.py                 # Strategy conformance replay & Kendall-tau diff
      orchestrator.py           # Top-level sequence generation & auto-record orchestration
      validation.py             # Split from repair.py: validate_manual_sequence, feasibility checks, root-cause triage, single-part path check
      repair.py                 # Split from repair.py: diagnose_and_fix_sequence & repair passes
      strategies/
        __init__.py
        forward.py
        disassembly.py
        beam.py
    simulation/
      __init__.py
      engine.py                 # Split from simulator.py: simulate_sequence, prefix cache, report persistence, badge
      geometry_checks.py        # Split from simulator.py: triangle/segment intersections, coplanar overlap, interference depth
      physics_checks.py         # Split from simulator.py: gravity support, fastener-after-host, tool-cone checks
    export/
      __init__.py
      sheet_planner.py          # Split from pdf_exporter.py: plan_sheets, summarize_sheet_plan, build_sheet_specs, page range
      pdf_renderer.py           # Split from pdf_exporter.py: export_pdf_and_pngs (Playwright + sheet-renderer)
      interactive_html.py       # Split from pdf_exporter.py: export_interactive_html
      bom_exporter.py           # Split from pdf_exporter.py: export_bom_csv_bytes, export_bom_xlsx_bytes
      readiness.py              # Export readiness & state hash verification
      pdf3d_exporter.py         # Moved from pdf3d_exporter.py
      u3d_writer.py             # Moved from u3d_writer.py
    ml/
      __init__.py
      part_classifier.py        # Lightweight deterministic part-role classifier & feature extraction
      sequence_scorer.py        # Pairwise scorer weights
      decision_logger.py        # Approved decision dataset logging
    i18n/
      __init__.py
      translator.py
    static/
      index.html
```

### Backend File Mapping Summary

| Current Path | New Location | Notes |
| --- | --- | --- |
| `app/main.py` | `app/main.py` + `app/core/*` + `app/api/*` + `app/projects/*` | Shrinks from 3,639 lines to ~120-line entrypoint |
| `app/models.py` | `app/schemas/{common,cad,sequencing,project,simulation,export}.py` | Split by domain + move inline `*Request` schemas out of `main.py` |
| `app/job_manager.py` | `app/core/jobs.py` | Co-located with job locking/pruning |
| `app/browser_utils.py` | `app/core/browser.py` | Runtime browser capability checks |
| `app/step_parser.py`, `parse_worker.py`, `tessellator.py`, `model_checks.py`, `subassemblies.py` | `app/cad/*` | All STEP/B-Rep/mesh/subassembly logic grouped together |
| `app/project_migration.py` | `app/projects/migration.py` | Alongside `store.py`, `summaries.py`, `variants.py`, `revisions.py` |
| `app/sequencing/core.py` | `app/sequencing/constants.py` + `app/sequencing/geometry.py` | Separates static tables from geometry/raycasting |
| `app/sequencing/repair.py` | `app/sequencing/validation.py` + `app/sequencing/repair.py` | Separates read-only validation/triage from mutating repair passes |
| `app/sequence_engine.py` | Removed (or temporary shim) | Update callers/tests to import from `app.sequencing` directly |
| `app/simulator.py` | `app/simulation/{engine,geometry_checks,physics_checks}.py` | Clean split between orchestration, math, and assembly rules |
| `app/pdf_exporter.py` | `app/export/{sheet_planner,pdf_renderer,interactive_html,bom_exporter}.py` | Separates layout planning, Playwright rendering, HTML, and BOM |
| `app/pdf3d_exporter.py`, `app/u3d_writer.py` | `app/export/{pdf3d_exporter,u3d_writer}.py` | Co-located with all export modules |
| `app/part_classifier.py`, `sequence_scorer.py`, `decision_logger.py` | `app/ml/*` | Isolated ML/scoring utilities |

---

## 3. Proposed Frontend Structure (`frontend/src/`)

Adopt a **feature-based** layout with a typed `api/` layer, modular `types/`, and decomposed UI components.

```text
frontend/src/
  main.tsx
  App.tsx                       # App shell (~150-250 lines): top-level state/context + HomeView vs WorkbenchLayout
  styles/
    index.css                   # Moved from src/index.css (optionally split into base.css, workbench.css, modals.css)
  types/
    index.ts                    # Barrel export
    cad.ts                      # AssemblyNode, BoundingBox, JointSpec, ModelChecks, SubassemblySpec
    project.ts                  # ImportResult, ProjectFile, ProjectDraft, ProjectSettings, ProjectSummary, BuildVariant
    sequencing.ts               # AssemblyStep, StepPart, StepCamera, PrecedenceDAG, SequenceDiagnosticIssue, StrategyScore
    simulation.ts               # SimulationReport, SimulationBadge, SimulationPathSegment, PlaybackOverlays
    export.ts                   # ExportReadinessReport, JobStatus, HealthInfo, SheetPlan types
  api/
    client.ts                   # Typed fetch wrapper, HTTP error parsing, AbortSignal helpers
    projects.ts                 # upload, importSample, openRecent, saveProject, drafts, orient, reset, variants, revisions
    sequencing.ts               # autoRecord, autofill, validateSequence, autoFix, checkPath, mountingTree, baseSuggestion
    simulation.ts               # simulate, simulateJob, simulationBadge, simulationReport, approveSequence
    export.ts                   # readiness, sheetPlan, sheetSpec, pdfJob, pdf3dJob, interactiveHtml, bomCsv/Xlsx, openPath
    jobs.ts                     # pollJob, cancelJob, stopUseBest
  constants/
    strategies.ts
  utils/
    partThumbnails.ts
    preferences.ts
    units.ts
    stepOperations.ts           # Extracted from App.tsx (createStepListOps, gatherLeafNodes, etc.)
  components/                   # Shared, reusable UI primitives
    ui/
      ConfirmActionModal.tsx
      GlobalLoadingIndicator.tsx
      SideAccordionSection.tsx  # Extracted from App.tsx
    PartIcon.tsx
  features/
    home/
      HomeView.tsx
    workbench/
      WorkbenchLayout.tsx       # Header, banners (readiness/warnings/draft), resizable sidebar, 3D viewport, bottom drawer
      WorkbenchHeader.tsx       # Extracted from App.tsx header section
      SetupStagePanel.tsx
      SequenceStagePanel.tsx
      ReviewStagePanel.tsx
      ExportStagePanel.tsx
      ProjectSettingsModal.tsx
      BomMetaModal.tsx
      CompareBuildsModal.tsx
      RevisionDiffModal.tsx
      hooks/
        useProjectLifecycle.ts
        useVariantEditor.ts
        useWorkspaceLayout.ts   # Extracted from App.tsx (pane width, drawer height, compact viewport resize)
    viewer/
      CadViewer.tsx             # Canvas orchestrator (~250-350 lines)
      PartMesh.tsx              # Extracted from CadViewer.tsx
      ExplodeArrows.tsx         # Extracted from CadViewer.tsx
      PathPreviewOverlay.tsx    # Extracted from CadViewer.tsx
      CameraRig.tsx             # Extracted from CadViewer.tsx
      CanvasHUD.tsx
      CanvasHUDContent.tsx
      hooks/
        useViewportSelection.ts
    steps/
      StepEditorPanel.tsx       # Thin orchestrator (~250-350 lines)
      StepList.tsx              # Extracted from StepEditorPanel.tsx
      StepInspector.tsx         # Extracted from StepEditorPanel.tsx (ActiveStepInspector)
      StepPartRow.tsx           # Extracted from StepEditorPanel.tsx
      StepTimeline.tsx
      TimelineTransport.tsx
      SubassemblyPanel.tsx
      AssemblyTree.tsx
    recording/
      RecordSequencePanel.tsx
      RecordStepsHudPanel.tsx
      RecordingToolbar.tsx
      StrategyConfigBar.tsx
      BaseAxisBanner.tsx
      HardwareClusterCard.tsx
      MountingTreeTab.tsx
      PartsTreeTab.tsx
      SequenceStepsTab.tsx
      hooks/
        useAutoRecord.ts
    simulation/
      BuildPlaybackBar.tsx
      hooks/
        useSimulation.ts
    export/
      ExportPdfModal.tsx        # Split into modal container + StaticSheetTab + ThreeDPdfTab + BomExportSection
      LiveSheetPreview.tsx
```

---

## 4. Root, Desktop & Tests Organization

### Root & Packaging
- Keep `setup.bat`, `setup.sh`, `start.bat`, `start.sh`, `pytest.ini`, `README.md` at repo root.
- Keep `desktop/` and `sheet-renderer/` at top level so `frontend/vite.config.ts`, `desktop/package.json` (`extraResources`), and `SHEET_RENDERER_DIR` stay intact.
- Clean up stray root build artifact `build_out.txt` (and add `build_out.txt` / `*.log` to `.gitignore`).
- Optionally consolidate planning/dev logs (`log.md`, `reference/*.md`) under `docs/` (keeping `reference/` PDFs if preferred).

### Tests (`tests/`)
Reorganize the 38+ test files by domain & test tier while preserving `tests/conftest.py` and `tests/fixtures/`:

```text
tests/
  conftest.py
  fixtures/
    build_fixtures.py
    *.step
  unit/
    test_step_parser.py
    test_model_checks.py
    test_part_classifier.py
    test_sequence_scorer.py
    test_sequencing_dag_and_tree.py
    test_sequencing_strategies.py
    test_sequencing_repair.py
    test_simulator_physics.py
    test_sheet_planner.py
    test_u3d_writer.py
    test_security_and_paths.py
    test_project_migration.py
  integration/
    test_api_health_and_projects.py
    test_api_variants_and_revisions.py
    test_api_sequencing_and_autorecord.py
    test_api_simulation.py
    test_api_export_pdf_and_bom.py
    test_api_export_3d_pdf.py
    test_concurrency_and_jobs.py
  e2e/
    test_browser_smoke.py
    test_full_workflow_and_acceptance.py
```

*(Note: Alternatively, existing `tests/test_*.py` filenames can be kept and only their imports updated if you prefer preserving historical test names.)*

---

## 5. Phased Execution Plan

### Phase 1 — Backend Core, Schemas & Standalone Packages
1. Create `backend/app/core/`, `schemas/`, `cad/`, `projects/`, `ml/`.
2. Split `models.py` + inline request schemas from `main.py` into `schemas/*`.
3. Move standalone modules (`step_parser.py`, `tessellator.py`, `model_checks.py`, `subassemblies.py`, `part_classifier.py`, `sequence_scorer.py`, `decision_logger.py`, `project_migration.py`, `job_manager.py`, `browser_utils.py`).
4. Verify backend imports and run fast unit tests.

### Phase 2 — Backend Monolith Splits (`main.py`, `simulator.py`, `pdf_exporter.py`, `sequencing/`)
1. Split `sequencing/core.py` -> `constants.py` + `geometry.py`, and `sequencing/repair.py` -> `validation.py` + `repair.py`.
2. Split `simulator.py` -> `simulation/{engine,geometry_checks,physics_checks}.py`.
3. Split `pdf_exporter.py` -> `export/{sheet_planner,pdf_renderer,interactive_html,bom_exporter}.py` and move `pdf3d_exporter.py`, `u3d_writer.py`.
4. Extract business helpers from `main.py` into `projects/*` and `export/readiness.py`, and split all routes into `api/*.py` routers mounted in a slim `main.py`.
5. Run the full `pytest` suite.

### Phase 3 — Frontend Types, API Client & Utils
1. Split `src/types.ts` into `src/types/{cad,project,sequencing,simulation,export,index}.ts`.
2. Create `src/api/{client,projects,sequencing,simulation,export,jobs}.ts` and extract `src/utils/stepOperations.ts`.
3. Run `npm run test` (`tsc --noEmit`) and `npm run build`.

### Phase 4 — Frontend Feature Reorganization & Component Splitting
1. Create `src/features/*` and `src/components/ui/*`; move existing components/hooks into their feature folders.
2. Decompose `App.tsx` by extracting `WorkbenchLayout`, `WorkbenchHeader`, `SideAccordionSection`, and `useWorkspaceLayout`.
3. Split `StepEditorPanel.tsx`, `CadViewer.tsx`, and `ExportPdfModal.tsx` into focused sub-components.
4. Run `tsc --noEmit`, `vite build`, and verify served app via backend + `desktop/` check.

### Phase 5 — Test Reorganization & Cleanup
1. Update `tests/` imports (and reorganize `tests/` into `unit/`, `integration/`, `e2e/` if approved).
2. Remove temporary compatibility shims (`sequence_engine.py`, etc., if approved).
3. Clean up `build_out.txt`, update `.gitignore` and `README.md`, and run final full verification (`pytest` + `tsc --noEmit` + `vite build`).
