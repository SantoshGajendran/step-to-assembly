# STEP-to-Assembly Comprehensive Audit & Consolidated Improvement Plan

**Document Status:** Execution-ready architectural & engineering improvement plan consolidating the three codebase audit reports against live source verification.  
**Repository Baseline:**
- **Backend:** `16,942` lines across 20 files in `backend/app/*.py` (`backend/app/sequence_engine.py` is `6,870` lines / `320,787` bytes).
- **Frontend:** `11,481` lines across 17 files in `frontend/src/*.{ts,tsx}` (`frontend/src/App.tsx` is `4,504` lines with `98` `useState` hooks).
- **Test Suite:** 38 `tests/test_*.py` files (with `109 passed, 3 deselected` recorded on the Phase 0–7 consolidated fast sweep prior to this plan).
- **Invariants Preserved:** Strictly maintains `PRJ-01` (`models.py` / `sequence_engine.py` / `project_migration.py` cross-module consistency), `PRJ-02` (never falsify `collision_free`), and `PRJ-03` (backend-authoritative diagnostics).

---

## 1. Audit Fact-Check & Scope Filtering

Before defining implementation tasks, every claim from the three audit reports was checked directly against the live workspace so no effort is wasted on misreadings or unsafe changes:

### Confirmed True (Included in This Plan)
- **Single-sequence / no multi-variant support:** `ProjectFile` and `ImportResult` hold only one `steps`, one optional `recorded_sequence`, and one shared `settings`; `sequenceSource` in `App.tsx` is binary (`automatic | recorded`); Revision carry-over mutates target `project.json`.
- **Silent destructive actions & native browser dialogs:** Toolbar `Reset` (`App.tsx:2370`, titled `"Reset sequence to auto-inferred"`) calls `POST /api/project/{file_hash}/reset` (`main.py:1912-1940`), deleting `project.json`, removing active draft (`project.draft.json`), and resetting settings with zero confirmation. `handleDeleteRecent` (`App.tsx:488-494`) deletes cache and uploaded STEP files without confirmation. `App.tsx` uses `window.confirm` (4 places: lines `377`, `417`, `466`, `2233`) and `window.prompt` (`826`).
- **Unprotected cache pruning:** `_prune_cache_disk_usage_locked()` (`main.py:805-822`) sorts strictly by `st_mtime` and deletes cache directories without excluding active/open projects, projects with unsaved drafts, or active job hashes.
- **Latent bugs & technical debt:**
  - `simulator.py:876, 895-896` uses undefined annotation `UnitNode` instead of `AssemblyNode`.
  - Recursive `dfs()` in `build_precedence_dag()` (`sequence_engine.py:1172-1183`) and recursive `visit()` in `solve_mounting_tree_sequence()` (`sequence_engine.py:1672-1680`) risk `RecursionError` on >1,000-node chains.
  - Stale-cache sequence regeneration (`main.py:495`) and `reset_project` (`main.py:1935`) pass `up_axis="+Y"` on unrotated trees instead of `up_axis_suggested or "+Y"`.
  - Divergent constants: `solver_rule_version` defaults to `2` in `models.py:413` vs `3` in `main.py:537`; `SIMULATOR_VERSION = "1.1.0"` (`simulator.py:43`) vs `SimulationBadge.simulator_version = "1.0.0"` (`models.py:596`); thumbnail size check `len(b64) > 700_000` with `"512 KB limit"` error (`main.py:775-776`); undo/redo cap `25` in draft autosave vs `29`/`30` in `App.tsx`.
  - `CORSMiddleware` allows `allow_origins=["*"]` (`main.py:153`) without origin scoping.
  - `list_recent_projects()` (`main.py:700-714`) deserializes every full `import_result.json` on each dashboard refresh.
  - `desktop/main.js` lacks a single-instance OS mutex (`app.requestSingleInstanceLock()`).
  - Monolithic `sequence_engine.py` (`6,870` lines), `App.tsx` (`4,504` lines), and `RecordSequencePanel.tsx`.
- **Broken legacy Playwright selectors:** `test_c3_pdf_and_acceptance.py:84` and `test_stage1_usability_and_safety.py:216` hard-code `button:has-text('Confirm FR1359')` (and `'Auto-Record Rest'`), whereas the UI now displays `Confirm Base (FR1359) & +Y` and `Auto Rest`.

### Rejected / Disproven Claims (Excluded or Corrected)
- **`_effective_solver_up_axis()` ignores `+Z` / `-Y` / `-Z` (Report 1 §1.1):** *Misread.* `apply_up_axis_to_result()` (`project_migration.py:159-205`) rotates cached geometry so the chosen `up_axis` maps onto canonical `+Y`. Returning `"+Y"` for rotated trees is required; only unrotated regeneration (`main.py:495`, `1935`) and unsaved `up_axis` mismatches are bugs.
- **`WorkflowProgressRail` competes with the header (Report 1 §2.5, Report 2 §U4):** *Stale.* `WorkflowProgressRail.tsx` is not imported or rendered anywhere in `App.tsx`.
- **`ExportPdfModal` ignores active editor `sequenceSource` (Report 2 §L2):** *False.* `ExportPdfModal.tsx:72-74` initializes from `activeSequenceSource`.
- **Skip simulation invalidation on `suppressed_leaf_ids` / `geometry_exemptions` / `joints` (Report 3 §L-3, §L-9):** *Unsafe — do not implement.* Those settings change physical verification outcomes (`compute_step_state_hash` in `simulator.py:161-189` already excludes cosmetic print settings like `page_size`, `logo`, `company_name`).
- **Replace server `/draft` API with browser `localStorage` only (Report 3 §L-8):** *Regression — do not implement.* Server rolling drafts (`project.draft.json` + `.prev.json`) handle >5 MB CAD payloads reliably across sessions.
- **Sequential `placed_ids` / `placed_rt` update in simulator is a bug (Report 3 §T-6):** *Misread.* Sequential scene accumulation step-by-step is intentional assembly simulation.
- **Scale & stack claims (`120K/200K LOC`, Redis, Yjs):** Inflated LOC count (`28.4K` real lines total) and distributed-collaboration dependencies are out of scope for this local workstation application.

### Plan v3 Status Reconciliation (Live Codebase Reality vs. Pasted Plan v3 Report)
Several items marked "Not Implemented / Partial" in the Plan v3 status table were **already completed and verified** (`109 passed` consolidated fast run prior to Phase A–D):
- **Done in live code:** 4 missing simulator fixtures & 500-part seq+sim benchmark (`test_phase1_fixtures_and_scaling.py`), `Gearbox` stage/memory audit + `MD3400` `@pytest.mark.slow` timing test (`test_phase1_audit_timings.py`), `<= 5` primary strategy cap + `<optgroup label="Advanced">` + applicability rules (`exposure_band_margin` restricted to `exposure_peel`, `profile` disabled on `mounting_tree_*` in `RecordSequencePanel.tsx`, `test_phase2_strategy_conformance.py`), `subassembly_first` completion & `_solve_beam_sequence` budget-truncation step concatenation, 1-click `Confirm Base & Up Axis` banner & BOM role/CSV preview UI (`test_phase3_inputs_and_revb.py`), Phase 6 opt-in `decision_logger.py` & `part_classifier.py` bootstrap CI baseline (`test_phase6_logger_and_baseline.py`), Phase 7 header `sim-state-badge` & `provenance-status-strip` + 3-scenario Playwright smoke test (`test_phase7_browser_smoke.py`), itemized `unchecked_items` + `RunSpec` in **all 3 exports** (`pdf_exporter.py:302, 893` and `pdf3d_exporter.py:221`), solver-only proxy ranking (`_sequence_coverage` + `_compute_effort_metrics`) deferring `diagnose_and_fix_sequence` to the Auto winner, and `diagnose_and_fix_sequence` re-simulation verification before commit (`sequence_engine.py:6630-6685`).
- **Genuine Plan v3 gaps carried into Phases A–D below:** 5 named Phase 0a audit tests under exact contract names, explicit UI warning banner/pill when Beam truncates, `JobManager` encapsulation, `trimesh.load()` timeout/corruption guard, Electron `requestSingleInstanceLock()` + air-gap bundling docs, named engineer reference order on `MD3400`, and the 5 formal project decisions (`Section 8`).

---

## 2. Target Delivery Roadmap

```
Phase A (1-2 days): Bug Fixes, Security, Cache Safety & Test Stabilization
   └── Gate A: All fast unit/API + updated Playwright tests green
Phase B (1-2 days): Confirmation UX, Safe Resets & Progressive UI Polish
   └── Gate B: Zero native confirm/prompt dialogs; Reset Sequence != Reset Project
Phase C (3-5 days): Named Independent Build Variants & Side-by-Side Comparison
   └── Gate C: Multi-variant CRUD, isolated sim/export hashes, Variant Compare modal
Phase D (3-5 days): Codebase Decomposition, O(1) Dashboard Perf & Desktop Hardening
   └── Gate D: Facade-preserved module split, summary sidecar, full regression green
```

---

## 3. Phase A — Correctness, Latent Crashes, Security & Test Stabilization

### A.1 Fix Undefined `UnitNode` & Divergent Constants
- **Files:** `backend/app/simulator.py`, `backend/app/models.py`, `backend/app/main.py`
- **Changes:**
  1. Replace all `UnitNode` type annotations in `simulator.py` (`lines 876, 895, 896`) with `AssemblyNode`. Run a static annotation check across `backend/app/*.py` (`typing.get_type_hints()`).
  2. Define `CURRENT_SOLVER_RULE_VERSION = 3` in `models.py` (keep `ProjectSettings.solver_rule_version` migration behavior backward-compatible for `project.json` schema v1/v2 detection cleanly, or centralize `DEFAULT_NEW_PROJECT_RULE_VERSION = 3` for new imports/resets).
  3. Import `SIMULATOR_VERSION` from `simulator.py` (or share via `models.py` constant) so `SimulationBadge.simulator_version` defaults match `SIMULATOR_VERSION` (`"1.1.0"`).
  4. Standardize thumbnail limit check in `main.py:775` (`len(raw_bytes) > 512 * 1024`) after base64 decode rather than checking encoded length `> 700_000`.
  5. Unify frontend/draft undo-redo stack retention to `30` entries across `App.tsx` (`slice(-30)`) and draft payloads.

### A.2 Convert Recursive Graph/Tree Traversals to Iterative Stacks
- **Files:** `backend/app/sequence_engine.py`
- **Changes:**
  1. Replace nested recursive `dfs(node)` in `build_precedence_dag()` (`lines 1172-1183`) with an explicit `(node, iter_idx)` work stack maintaining identical `0 / 1 / 2` visitation states and deterministic `cycle_edges` order.
  2. Replace nested recursive `visit(unit_id)` in `solve_mounting_tree_sequence()` (`lines 1672-1680`) with an explicit stack producing identical preorder DFS traversal.

### A.3 Fix Unrotated Cache Recovery, Reset Up-Axis & Multi-Mode Lock Protection
- **Files:** `backend/app/main.py`, `backend/app/sequence_engine.py`
- **Changes:**
  1. In `main.py:495` (stale sequencer cache regeneration) and `main.py:1935` (`reset_project`), pass `up_axis=(cached.settings.up_axis_suggested or "+Y")` / `(raw_result.settings.up_axis_suggested or "+Y")` instead of hardcoded `"+Y"` since those paths operate on raw unrotated `tree` geometry.
  2. In `validate-sequence`, `auto-fix`, and `auto-record`: if `req.settings` supplies an `up_axis` different from the saved `project.json` `up_axis` (unsaved client rotation), rotate the hydrated result in memory with `apply_up_axis_to_result(..., eff_settings.up_axis)` before calling the solver, preventing axis mismatch when the user hasn't clicked Save yet.
  3. Unify locked-step protection in `generate_auto_recorded_sequence` and `start_auto_record_job`: collect all locked step indices/unit IDs from both `req.existing_steps` and saved `recorded_sequence.steps` so `remaining` and `selection` can never overwrite or split a locked step.

### A.4 Cache Pruning Protection, `.stepasm` Hash Integrity & Localhost Hardening
- **Files:** `backend/app/main.py`, `backend/app/simulator.py`
- **Changes:**
  1. Maintain an in-memory `_active_project_hashes: dict[str, float]` / active-job hash lookup plus check for `project.draft.json` presence inside `_prune_cache_disk_usage_locked()`: never evict projects with active jobs, active drafts, recently opened session leases, or the newest `N` (`MIN_PROTECTED_RECENT = 5`) projects.
  2. In `import_stepasm_bundle` (`main.py:1821`), enforce `pf.file_hash = file_hash` (or reject if `manifest.json` exists with a mismatching `file_hash`) so imported projects cannot bind foreign project metadata to a different STEP binary.
  3. Restrict `CORSMiddleware` in `main.py:152-156` to explicit loopback origins via `allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$"`.
  4. Enforce bounding on `_PREFIX_CACHE_ACCESS_ORDER` / `_PREFIX_CACHE_LOCKS` (`simulator.py:48-51`) per `MAX_PREFIX_CACHE_ENTRIES` + LRU cleanup on project delete, and add `thin_wall` exact mesh proximity fallback in `_local_interference_depth` when `min_thick < 2.0 * sample_spacing`.

### A.5 Stabilize Brittle Playwright Selectors & Close 5 Missing Phase 0a Named Tests
- **Files:** `frontend/src/components/RecordSequencePanel.tsx`, `tests/test_c3_pdf_and_acceptance.py`, `tests/test_stage1_usability_and_safety.py`, `tests/test_phase0_named_audit.py`
- **Changes:**
  1. Add stable attributes: `data-testid="confirm-base-btn"` on the 1-click base confirmation button, `data-testid="auto-record-btn"` on Auto-Record / Auto Rest, and `data-testid="reset-project-btn"` / `data-testid="reset-sequence-btn"` once split in Phase B.
  2. Update `test_c3_pdf_and_acceptance.py` and `test_stage1_usability_and_safety.py` to fetch expected base `part_no` from `/api/project/{hash}/base-suggestion` and click `get_by_test_id("confirm-base-btn")` and `get_by_test_id("auto-record-btn")` (plus add an assertion covering empty `baseSuggestion`).
  3. Add the **5 exact named Phase 0a contract tests** to `tests/test_phase0_named_audit.py`:
     - `test_sim_missing_or_corrupt_mesh_forces_red_and_blocks_pass`
     - `test_autofix_rejects_stale_sim_hash_and_resimulates_before_commit`
     - `test_tool_cone_unchecked_never_passes_and_same_step_fastener_host_flagged`
     - `test_export_aborts_when_pre_export_save_fails`
     - `test_3d_pdf_failed_job_or_poll_recovers_cleanly_without_stuck_spinner`

### A.6 Beam Truncation UI Disclosure
- **Files:** `backend/app/sequence_engine.py`, `backend/app/main.py`, `frontend/src/components/RecordSequencePanel.tsx`
- **Changes:** Emit `beam_truncated: bool` + `truncation_reason` in `/auto-record-meta` whenever `_solve_beam_sequence` hits `max_checks`, and render an amber info badge/warning in `RecordSequencePanel` (`"Beam hit check budget; inner core completed with Reverse Disassembly"`) alongside existing step notes.

### Phase A Verification Gate
- Unit & API tests: all 23/23 Phase 0a named audit tests passing, 1,200-node iterative DFS parity test, 4-axis (`+Y/+Z/-Y/-Z`) orientation consistency across `validate` / `auto-record` / `reset` / cache-recovery, bundle hash tamper rejection (`400`), cache pruning protection test, `typing.get_type_hints` check, plus green runs of `test_c3_pdf_and_acceptance.py` and `test_stage1_usability_and_safety.py`.

---

## 4. Phase B — Safety Controls, Confirmation UX & Progressive Disclosure

### B.1 Separate `Reset Sequence Only` vs. `Reset Full Project`
- **Files:** `backend/app/main.py`, `frontend/src/App.tsx`
- **Changes:**
  1. Add `POST /api/project/{file_hash}/reset-sequence` returning the project with `recorded_sequence = None` (or resetting active variant in Phase C) **without** deleting `project.json`, `settings`, `role_overrides`, `joints`, `learned_rules`, or `part_metadata`.
  2. Keep `POST /api/project/{file_hash}/reset` strictly as **Reset Full Project** and label both explicitly in the UI (remove the ambiguous small icon button titled `"Reset sequence to auto-inferred"`).

### B.2 Unified `ConfirmActionModal` (Zero Native Browser Dialogs)
- **Files:** New `frontend/src/components/ConfirmActionModal.tsx`, `frontend/src/App.tsx`, `frontend/src/components/RecordSequencePanel.tsx`
- **Changes:**
  1. Replace all 4 `window.confirm(...)` calls, `window.prompt(...)` (diagnostics copy dialog), `handleDeleteRecent(fileHash)`, `resetProject()`, `handleResetToAutoBaseline()`, and clear-sequence confirmations with one styled `ConfirmActionModal` (`title`, `scopeSummary`, `consequences: string[]`, optional `secondaryAction` e.g. *"Save / Duplicate Snapshot First"*, `confirmLabel`, `danger?: boolean`).
  2. Move deleted recent projects to `CACHE_DIR/.trash/<hash>` with a timed toast *"Undo Delete"* (or auto-purge after retention / next prune) so accidental deletion of recent projects is recoverable.

### B.3 UI Manageability, Typography & Progressive Disclosure
- **Files:** `frontend/src/App.tsx`, `frontend/src/components/RecordSequencePanel.tsx`, `frontend/src/components/StepEditorPanel.tsx`, `frontend/src/components/WorkflowProgressRail.tsx`
- **Changes:**
  1. **Decide single navigation strip:** Either integrate `WorkflowProgressRail.tsx` cleanly as the sole slim stage indicator below the header (wired to real state) or delete the orphaned unused file so zero dead components remain.
  2. **Simple vs. Advanced workbench toggle:** In Simple mode (default on first run), show core flow cleanly: `Base & Up-Axis Confirmation` -> `Auto-Record (Auto Best)` -> `Validate / Simulate` -> `Export PDF`; tuck deadlock SCCs, forced-precedence graph, rule memory, and secondary strategies inside an explicit `"Advanced Diagnostics & Solver"` toggle/drawer.
  3. **Typography & accessibility pass:** Lift clickable operational labels/controls from `9–10px` to `>= 11–12px`; add visible labels/aria-labels for icon-only destructive controls; add responsive wrap/overflow handling cleanly down to `1280x800` and `1024x768`.
  4. **Settings Undo/Redo & Error Telemetry:** Include `settings` snapshots in `GlobalUndoEntry` (`App.tsx:75`) and standardize API error payloads (`{"error_code": "...", "detail": "...", "context": {...}}`) with a 1-click **"Copy Error Details"** button in UI alerts.

### Phase B Verification Gate
- Static check confirming zero `window.confirm` / `window.prompt` calls remain in `frontend/src/`.
- API + Playwright tests covering: `Reset Sequence` preserving `role_overrides`/`part_metadata`, `ConfirmActionModal` guarding `Reset Full Project` & `Delete Recent`, Undo Delete recovery, and `Ctrl+Z` restoring a `settings` change.

---

## 5. Phase C — Named Independent Build Variants ("Independent Builds per Option")

*Directly resolves the core workflow constraint where each STEP project only supports a single edited build.*

### C.1 Data Model (`backend/app/models.py`, `backend/app/project_migration.py`, `frontend/src/types.ts`)
- Add `BuildVariant` model:
  ```python
  class BuildVariant(BaseModel):
      variant_id: str
      name: str
      description: str = ""
      is_baseline: bool = False
      steps: list[AssemblyStep] = Field(default_factory=list)
      raw_steps: list[AssemblyStep] = Field(default_factory=list)
      provenance: Optional[SequenceProvenance] = None
      # Variant-scoped configuration (shared CAD tree stays at project level)
      sequence_strategy: SequenceStrategyChoice = "auto"
      category_profile: CategoryProfileChoice = "generic"
      fastener_order: Literal["after_host", "batch_end"] = "after_host"
      line_axis: Optional[Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"]] = None
      exposure_band_margin: float = 0.25
      role_overrides: Optional[dict[str, str]] = None
      sequence_constraints: Optional[list[SequenceConstraint]] = None
      included_subassembly_ids: Optional[list[str]] = None
      include_subassemblies: bool = True
      created_at: str = ""
      updated_at: str = ""
  ```
- Extend `ProjectFile` and `ImportResult` with:
  - `build_variants: list[BuildVariant] = Field(default_factory=list)`
  - `active_variant_id: Optional[str] = None`
- **Seamless backward compatibility:** On load (`migrate_project_file`), if `build_variants` is empty, automatically synthesize `"baseline"` (`Auto Baseline`, `is_baseline=True` from `steps`) and `"rec_1"` (`Custom Build 1` from `recorded_sequence` if present) without breaking existing `project.json` files or REST callers; keep `steps` / `recorded_sequence` synced with the active variant on save.

### C.2 Variant CRUD, Per-Variant Simulation/Export & Diff API (`backend/app/main.py`, `backend/app/simulator.py`)
- Add endpoints:
  - `GET /api/project/{file_hash}/variants`
  - `POST /api/project/{file_hash}/variants` (create empty, from current baseline, or duplicate existing variant)
  - `PATCH /api/project/{file_hash}/variants/{variant_id}` (rename, update description/variant-scoped options, switch active)
  - `DELETE /api/project/{file_hash}/variants/{variant_id}` (block deleting last remaining variant; require confirmation in UI)
  - `GET /api/project/{file_hash}/variants/compare?a={vid_a}&b={vid_b}` (returns Kendall-tau distance, step-count delta, moved/re-stepped parts, direction diffs, `strategy_conformance`, `unresolved_count`, and simulation badge status for each variant).
- **Variant-isolated hashing & artifacts:**
  - Include `variant_id` (and variant-scoped settings) in `SimulationReport` storage (`CACHE_DIR/<hash>/sim_report_<variant_id>.json`) and export `state_hash` so editing or re-recording **Variant B** never marks **Variant A's** verified simulation or SOP export stale.
  - Wire `/auto-record` with `target_mode: Literal["new_variant", "replace_variant"] = "new_variant"` and optional `variant_name`, defaulting Auto-Record and Revision Carry-Over to creating/proposing a new named build variant instead of overwriting existing work.
  - Also persist evaluated `strategy_scores` alternatives per variant run (`strategy_alternatives` capped cleanly or cached per run) so clicking any chip in the Strategy Scoreboard switches immediately without re-running the solver.

### C.3 Frontend Variant Switcher, Compare Modal & Variant-Bound Export
- **Variant Selector Bar (`App.tsx` / `RecordSequencePanel.tsx`):**
  - Replace the confusing `automatic | recorded` binary toggle with an explicit **Working Build (`<Variant Name> • Saved / Unsaved`)** selector supporting `+ New Build`, `Duplicate`, `Rename`, `Delete`, and `Compare Builds`.
  - Show explicit state indicators on every variant option (`Clean / Unresolved`, `Verified / Stale / Not Simulated`).
- **Compare Builds Modal (`frontend/src/components/CompareBuildsModal.tsx`):**
  - Side-by-side comparison of any two `BuildVariant`s: strategy used, step count, covered leaf count, Kendall-tau / moved parts, unresolved issues, simulation verdict, and click-to-locate diff rows in the 3D viewer.
- **Export Modal (`ExportPdfModal.tsx`):**
  - Replace `automatic | recorded` radio with **Target Build Variant** selector (defaulting to `activeVariant`), lock variant/sequence edits while export jobs run, enforce explicit `"Save & Export"` when dirty, and auto-name outputs `<Assembly>_<VariantName>.pdf` / `.xlsx` / `.html`.

### Phase C Verification Gate
- Backend suite (`>= 10` tests): variant migration from legacy `project.json`, CRUD lifecycle, independent `simulation-badge` isolation between Variant A and Variant B, `/variants/compare` diff accuracy, Rev-B carry-over creating a new variant cleanly, and export state-hash isolation.
- Playwright E2E: Create 2 variants with different strategies (`bottom_up` vs `line_sweep`), verify different step orders coexist after reload, inspect `Compare Builds`, and export distinct variant PDFs.

---

## 6. Phase D — Maintainability, Backend Performance & Desktop Hardening

### D.1 Decompose `sequence_engine.py` (`6,870` Lines -> Modular Package)
- **Target Structure (`backend/app/sequencing/`):**
  - `core.py` (constants `TIER_*`, `CANDIDATE_DIRS`, geometry summaries `_AssemblyGeomSummary`, quantized `_get_geometry_digest`, effort & Kendall-tau metrics)
  - `classifiers.py` (`_classify_all_units`, category phases, fastener host detection, role override resolution)
  - `dag.py` (`_build_support_dag`, `build_precedence_dag`, `_apply_sequence_constraints`, clustering)
  - `mounting_tree.py` (`build_mounting_tree`, `solve_mounting_tree_sequence`)
  - `strategies/` (`disassembly.py`, `forward.py`, `beam.py`)
  - `repair.py` (`diagnose_and_fix_sequence`, `validate_manual_sequence`, `check_single_part_path`)
  - `replay.py` (`compute_manual_correction_diff`, `_strategy_primary_key_fn`, `replay_strategy_conformance`)
  - `orchestrator.py` (`generate_assembly_sequence`, `generate_auto_recorded_sequence`)
- Keep `backend/app/sequence_engine.py` as a clean compatibility facade re-exporting public and test-imported symbols until all callers migrate.

### D.2 Decompose `App.tsx` (`4,504` Lines) & `RecordSequencePanel.tsx`
- **Frontend Refactor:**
  - Extract custom state hooks/contexts in `frontend/src/hooks/`: `useProjectLifecycle.ts` (load, save, autosave draft, reset), `useVariantEditor.ts` (steps, variants, undo/redo including `settings`), `useAutoRecord.ts` (with `AbortController` cleanup on `file_hash` change), `useSimulation.ts`, and `useViewportSelection.ts` (locate outline, hide/isolate, ghosts).
  - Split `RecordSequencePanel.tsx` (`1,256` lines) into `RecordingToolbar.tsx`, `StrategyConfigBar.tsx`, `BaseAxisBanner.tsx`, `SequenceStepsTab.tsx`, `PartsTreeTab.tsx`, `MountingTreeTab.tsx`, and `HardwareClusterCard.tsx`.

### D.3 Backend Scalability, Thread-Safety & Electron Hardening
- **`project.summary.json` Sidecar (`main.py`):** Write a tiny summary JSON whenever `import_result.json`, `project.json`, `project.draft.json`, or `thumb.png` changes; update `list_recent_projects()` to read only `project.summary.json` (falling back lazily to `import_result.json` once if missing) for O(1)-per-project dashboard listing.
- **`JobManager` Service (`backend/app/job_manager.py`):** Encapsulate `_jobs`, `_job_timestamps`, `_cancelled_jobs`, `_stop_use_best_jobs`, `_auto_record_meta`, and `_hash_locks` into one class using `RLock` with documented acquisition order (`jobs_lock` -> never acquire `_hash_locks` inside `jobs_lock`).
- **Mesh Load Timeout (`simulator.py`):** Guard `trimesh.load()` against corrupt/hang meshes cleanly (bounded timeout/validation marking `geometry_check_status="corrupt"` cleanly instead of hanging worker threads).
- **Electron Single-Instance & Clean Shutdown (`desktop/main.js`):** Add `app.requestSingleInstanceLock()` (focusing the existing window if a second instance starts instead of spawning colliding backends) and document offline Playwright Chromium bundling for air-gapped installs.

### Phase D Verification Gate
- Zero circular-import or broken test-import regressions after `sequence_engine.py` facade split (`py_compile` + full pytest suite).
- Benchmark verifying `list_recent_projects()` scales cleanly (`< 50 ms` across 20 cached projects using `project.summary.json`).
- Frontend `npx tsc --noEmit && npm run build` green; all Phase 0–7 + Phase A–D unit, API, and Playwright smoke/E2E suites green.

---

## 7. Non-Negotiable Acceptance Checklist Across Every Phase

1. Every code change keeps `PRJ-01`, `PRJ-02`, and `PRJ-03` intact (no falsified `collision_free`, no silent setting mutation without state-hash update, no unverified exports).
2. All automated tests remain strictly isolated via `STEP_CACHE_DIR` / `STEP_OUTPUT_DIR` (`tests/conftest.py`).
3. Every deferred shop-floor item (`Phase 6c` multi-family LightGBM ranker training on `50–100+` human-edited builds across `>= 5` product families, and `Phase 8` shop-floor technician trial + commercial licensing review) remains explicitly separated from automated software engineering deliverables.

---

## 8. Open Decisions, Stop/Go Gates & Shop-Floor Ownership (Required From Project Owner)

| # | Decision / Gate | Options | Current Baseline / Recommendation | Unblocks |
|---|-----------------|---------|-----------------------------------|----------|
| **1** | **Red-to-Amber repair cap** | Keep `0` / Relax to `1` | **Keep `MAX_ADDED_AMBER_FINDINGS = 0`**; use `rejected_amber_repairs` telemetry to review empirically | Repair policy sign-off |
| **2** | **Simulation badge policy** | Strict 2-state / **3-state (`Passed`, `Passed with N unchecked`, `Failed`)** | **Confirmed 3-state** (prevents unconfirmed joints/tool cones from silently blocking valid SOP exports while printing itemized `unchecked_items`) | Export UX contract |
| **3** | **Cache LRU + global disk cap** | Per-project cap + `STEP_CACHE_MAX_MB` global budget | **Confirm** with Phase A.4 protection for active/draft/busy projects and delete purge | Cache housekeeping |
| **4** | **Shop-floor trial product & Reference Order owner** | `MD3400-1-V2.STEP` / `Gearbox_Assembly.step` / Other named product | **Must name 1 product + 1 manufacturing engineer** to author the ground-truth reference order (`reference_sequence`) for Kendall-tau & run the trial | **Phase 8** technician trial & Stop/Go Gate 1 |
| **5** | **Commercial release (Yes / No)** | Yes (Commercial product) / No (Internal tool) | **Must answer explicitly** — if Yes, external research datasets (`Fusion 360 Gallery` / `Assemble Them All`) remain strictly prohibited and every dependency requires license review | **Phase 6c** ML data policy & release checklist |
