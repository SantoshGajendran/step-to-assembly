# Verification Findings (`step-to-assembly`)

All classifications below follow strict reproduction rules. **No production code was modified.**
Verification tests live in [`backend/tests/verification/test_verify_findings.py`](test_verify_findings.py).

## Classification Legend
- **CONFIRMED** — Reproduced with an executable test or code inspection backed by verbatim pytest output in this document.
- **NOT REPRODUCED** — Tested and did not reproduce.
- **INTENTIONAL** — Backed by explicit code, docstring, or comment showing deliberate design.
- **CANNOT DETERMINE** — Requires frontend/browser/Electron/Playwright runtime reproduction not run in this pytest pass (or further design confirmation).

---

## Top-Priority Items (Executed First)

### 1. Ray-bundle origin inset toward bbox center — **CONFIRMED (BOTH FALSE NEGATIVE & FALSE POSITIVE)**
- **File:** `backend/app/sequencing/core.py:1168-1174`
- **Tests:**
  - `test_ray_inset_misses_collision_on_l_bracket`
  - `test_ray_inset_shifts_points_into_empty_interior_hollow_frame`
  - `test_ray_inset_hits_false_positive_on_hollow_frame_cavity`
- **Command:** `.venv\Scripts\python.exe -m pytest backend/tests/verification/test_verify_findings.py -v --tb=short -s`
- **Verbatim output:**
  ```text
  L-bracket sample pts total=40, overlapping obs XY=0
  L-bracket raw X min=0.000, Y max=100.000
  L-bracket +Z blockers (tol=2.0mm): []
  E   AssertionError: CONFIRMED: ray-bundle bbox-center inset missed collision on L-bracket at tol=2.0mm (blockers=[], expected=[1])

  Hollow frame raw pts in empty cavity: 0/80
  Hollow frame inset pts in empty cavity: 16/80
  Left-wall raw X=0 -> inset X=[0.9 0.9 0.9]
  Left-wall inner X=5 -> inset X=[5.81 5.81 5.81]
  Hollow frame +Z blockers (tol=2.0mm): []
  E   AssertionError: CONFIRMED: ray-bundle inset shifted hollow-frame points into empty air / missed blocker (raw_in_cavity=0, inset_in_cavity=16, blockers=[])

  Hollow frame vs clear interior bar (X in [5.2, 6.5]) blockers: [1]
  E   AssertionError: CONFIRMED FALSE POSITIVE: inset shifted inner-wall vertices into empty opening and reported collision with a physically clear interior bar (blockers=[1])
  ```
- **Why this matters:** For sheet-metal cabinets/enclosures/frames, insetting surface sample points toward the bbox center shifts **both** outer walls inward (missing outer-wall collisions) and inner walls into the empty interior cavity (16/80 vertices moved into empty air, causing false-positive collisions with bars passing cleanly through the opening). Note also that on the L-bracket test, `overlapping obs XY=0` indicates sparse sampling (40 pts total) contributed alongside the inset.

### 2. `NameError: name 'sp' is not defined` in revision carryover — **CONFIRMED**
- **File:** `backend/app/project_migration.py:503` (note: line 503, not 480 as originally reported)
- **Test:** `test_match_recorded_sequence_zero_volume_name_error`
- **Verbatim output:**
  ```text
  backend\tests\verification\test_verify_findings.py:361: in test_match_recorded_sequence_zero_volume_name_error
      match_recorded_sequence(tree, rec)
  backend\app\project_migration.py:503: in match_recorded_sequence
      "volume_mm3": float(node.volume_mm3 or getattr(sp, "volume_mm3", 0.0) or 0.0),
                                                     ^^
  E   NameError: name 'sp' is not defined
  ```
- **Trigger:** Any matched `AssemblyNode` whose `volume_mm3` is `0.0` (falsy).

### 3. `up_axis` rotation paths

#### 3a. Revision carryover double-rotates `subassembly_cameras` — **CONFIRMED**
- **File:** `backend/app/api/revisions.py:100-115`
- **Test:** `test_revision_carryover_double_rotates_subassembly_cameras`
- **Verbatim output:**
  ```text
  orig_cam.position=[0.0, 100.0, 0.0], saved_cam.position=[0.0, 0.0, 100.0]
  E   AssertionError: CONFIRMED: subassembly_cameras rotated again on already-hydrated source: [0.0, 100.0, 0.0] -> [0.0, 0.0, 100.0] (r_delta rotated it!)
  ```
- **Note:** Camera placed at `[0, 100, 0]` (since `[100, 0, 0]` lies on the X rotation axis and was invariant).

#### 3b. `save_project` does not rotate `recorded_sequence.raw_steps` — **CONFIRMED**
- **File:** `backend/app/api/projects.py:567-575`
- **Test:** `test_save_project_does_not_rotate_recorded_raw_steps`
- **Verbatim output:**
  ```text
  recorded.steps[0].remove_dir=[0.0, 0.0, -1.0], recorded.raw_steps[0].remove_dir=[0.0, 1.0, 0.0]
  E   AssertionError: CONFIRMED: save_project rotated recorded_sequence.steps ([0.0, 0.0, -1.0]) but left recorded_sequence.raw_steps unrotated ([0.0, 1.0, 0.0])
  ```

#### 3c. `confirmBaseAndAxis` stale closure & `/orient` dropping `raw_steps`/`provenance` — **CANNOT DETERMINE (frontend not yet run)**
- **Files:** `frontend/src/App.tsx:2737-2749`, `frontend/src/App.tsx:1103-1110`, `backend/app/api/projects.py:500-519`
- **Reason:** Identified statically in code review; needs a Vitest/React or Playwright test to reproduce end-to-end.

### 4. `state_hash` callers & export readiness

#### 4a. Auto-Fix omits `variant_id` from `compute_step_state_hash` — **CONFIRMED**
- **File:** `backend/app/api/sequencing.py:211-220` vs `backend/app/simulation/engine.py:235`
- **Test:** `test_autofix_omits_variant_id_from_state_hash`
- **Verbatim output:**
  ```text
  compute_step_state_hash call in _run_auto_fix_core:
     expected_hash = compute_step_state_hash(result.tree, req.steps, eff_settings)
  hash with variant_id=2b1a2a9638c94af0... vs without=868feb26b3a22869...
  E   AssertionError: CONFIRMED: compute_step_state_hash includes variant_id, but _run_auto_fix_core omits it, so variant simulation reports can never match expected_hash.
  ```

#### 4b. `get_simulation_badge` ignores `sequence_source="recorded"` — **CONFIRMED**
- **File:** `backend/app/api/simulation.py:150-161`
- **Test:** `test_simulation_badge_ignores_sequence_source_recorded`
- **Verbatim output:**
  ```text
  get_simulation_badge signature: (file_hash: 'str', variant_id: 'Optional[str]' = None)
  E   AssertionError: CONFIRMED: get_simulation_badge((file_hash: 'str', variant_id: 'Optional[str]' = None)) accepts no sequence_source parameter; it always hashes automatic saved_res.steps even if the report was run on recorded steps.
  ```

#### 4c. `hydrate_project_result` hashes `recorded_sequence` under active `baseline` variant — **CONFIRMED**
- **File:** `backend/app/projects/store.py:106-156`
- **Test:** `test_hydrate_baseline_variant_hashes_recorded_steps`
- **Verbatim output:**
  ```text
  active_variant_id=baseline
  hydrated.state_hash=9a452bb749a3d045...
  expected baseline  =8e1f7fc6f86df037...
  E   AssertionError: CONFIRMED: hydrate_project_result hashed recorded_sequence under active baseline variant (9a452bb749a3 != 8e1f7fc6f86d)
  ```

#### 4d. `build_live_export_result` drops `req.recorded_sequence` — **CONFIRMED**
- **File:** `backend/app/export/readiness.py:216-225`
- **Test:** `test_build_live_export_result_drops_req_recorded_sequence`
- **Verbatim output:**
  ```text
  expected recorded title='RECORDED_STEP', got='AUTO_STEP'
  E   AssertionError: CONFIRMED: build_live_export_result dropped req.recorded_sequence and returned 'AUTO_STEP'
  ```

#### 4e. `require_export_state_hash` rejects `state_hash=""` with HTTP 409 — **CONFIRMED**
- **File:** `backend/app/export/readiness.py:175-186`
- **Test:** `test_require_export_state_hash_rejects_empty_string` (PASSED — asserted 409 is raised)
- **Verbatim output:**
  ```text
  HTTP 409: Saved project state is out of date with your editor. Please save again before exporting.
  PASSED
  ```

### 5. 36-part simulation skip in Auto-Record — **CONFIRMED**
- **File:** `backend/app/sequencing/orchestrator.py:710-725`
- **Test:** `test_auto_record_36_part_simulation_skip_code_path`
- **Verbatim output:**
  ```text
  L385:     if len(active_subset) <= 36:
  L577:         # (<= 36 parts) so large assemblies (e.g., 150+ parts) don't block Auto-Record at 91%.
  L581:         if mode == "full" and glb_files and len(active_subset) <= 36:
  L612:         if "skip_simulation" in inspect.signature(diag_fn).parameters:
  L613:             diag_kwargs["skip_simulation"] = not bool(
  L616:                 and len(active_subset) <= 36
  L663:         if "skip_simulation" in inspect.signature(diag_fn).parameters:
  L664:             diag_kwargs["skip_simulation"] = True
  L694:     if mode == "remaining" or strategy != "auto":
  E   AssertionError: CONFIRMED: generate_auto_recorded_sequence skips finalist simulation whenever len(active_subset) > 36.
  ```
- **Note:** Comment on line 577 shows the 36-part cap was **intentional** for performance (*"so large assemblies (e.g., 150+ parts) don't block Auto-Record at 91%"*), **AND** `L694` simultaneously confirms the `strategy != "auto"` bug when `strategy=None`. Do not remove the cap before simulation speedups pass differential tests.

---

## Additional Backend Items Verified

### 6. `_RAW_RESULT_MEMO` returns shallow `model_copy()` — **CONFIRMED**
- **File:** `backend/app/projects/store.py:175-190`
- **Test:** `test_raw_result_memo_returns_shallow_copy`
- **Verbatim output:**
  ```text
  second.settings.tolerance_mm after mutating first: 999.0
  E   AssertionError: CONFIRMED: _RAW_RESULT_MEMO returns shallow model_copy(); nested mutation leaked across calls.
  ```

### 7. `JobManager.active_job_hashes()` misses in-flight imports without `result` — **CONFIRMED**
- **File:** `backend/app/job_manager.py:91-98`
- **Test:** `test_active_job_hashes_misses_inflight_import_without_result`
- **Verbatim output:**
  ```text
  protected={'imp_1234'}, expected to contain cafebabe12345678
  E   AssertionError: CONFIRMED: active_job_hashes() returned {'imp_1234'}; file_hash cafebabe12345678 is unprotected during in-flight import!
  ```

### 8. Contact graph cache poisoning (`scoped_cg_path` written to `default_cg_path`) — **CONFIRMED**
- **File:** `backend/app/sequencing/core.py:958-993`
- **Test:** `test_contact_graph_cache_poisoning_writes_scoped_to_default`
- **Verbatim output:**
  ```text
  L114:     default_cg_path = cache_dir / file_hash / "contact_graph.json"
  L115:     scoped_cg_path = cache_dir / file_hash / f"contact_graph_{unit_ids_hash[:8]}_{round(contact_tol_mm, 3)}.json"
  L116:     cg_path = scoped_cg_path if scoped_cg_path.exists() else default_cg_path
  L155:             atomic_write_text(scoped_cg_path, cg_payload)
  L156:             if not default_cg_path.exists():
  L157:                 atomic_write_text(default_cg_path, cg_payload)
  E   AssertionError: CONFIRMED: _prepare_solver_context writes scoped_cg_path payload into default_cg_path if missing.
  ```

### 9. `auto_record_meta` never includes `precedence_dag` — **CONFIRMED**
- **File:** `backend/app/api/sequencing.py:599-622`
- **Test:** `test_auto_record_meta_missing_precedence_dag`
- **Verbatim output:**
  ```text
  E   AssertionError: CONFIRMED: start_auto_record_job never writes 'precedence_dag' into auto_record_meta.
  ```

### 10. Scorer-guided rearrangement sets `collision_free=True, collision_checked=False` — **CONFIRMED**
- **File:** `backend/app/sequencing/repair.py:1335`
- **Test:** `test_scorer_guided_sets_collision_free_true_checked_false`
- **Verbatim output:**
  ```text
  E   AssertionError: CONFIRMED: repair.py scorer-guided move sets collision_free=True while collision_checked=False.
  ```

### 11. `/api/open-path` allows grandparent directory (e.g. `ROOT_DIR`) — **CONFIRMED**
- **File:** `backend/app/api/export.py:55-58, 328-334`
- **Test:** `test_open_path_allows_parent_directory_of_output`
- **Verbatim output:**
  ```text
  created={WindowsPath('.../output/test.pdf'), WindowsPath('.../output')}
  is grandparent/ROOT_DIR (...) allowed? True
  E   AssertionError: CONFIRMED: _track_app_export_path adds pdf.parent (.../output), so open_path's `target == p.parent` check allows opening ...!
  ```

---

## Intentional / Check-Before-Fixing Items

### 12. `api_approve_sequence` always returns `approved: False` — **INTENTIONAL**
- **File:** `backend/app/api/sequencing.py:180-189`
- **Test:** `test_approve_sequence_intentionally_disabled` (PASSED)
- **Quoted code & verbatim output:**
  ```text
  api_approve_sequence returned: {'approved': False, 'updates_count': 0, 'reason': 'synthetic_learning_disabled', 'detail': 'Sequence approval does not synthesize or persist learned strategy weights.'}
  docstring: Acknowledge manual approval without synthesizing or modifying global scorer weights.
  PASSED
  ```

### 13. Fasteners / torque steps pushed into `unchecked_items` — **CANNOT DETERMINE (likely intentional conservative policy)**
- **File:** `backend/app/simulation/engine.py:814-816, 1291-1294`
- **Quoted code:**
  ```python
  if not supported or (is_fast and not confirmed_fastener_order) or tool_required:
      confidence = "heuristic"
  ...
  for sr in step_reports:
      for pr in sr.parts:
          if pr.confidence in {"heuristic", "guessed"}:
              _add_unchecked(pr.unit_id, f"unconfirmed_joint_or_support:{pr.confidence}")
  ```
- **Reason:** Looks intentional to prevent unconfirmed fasteners/tool-required steps from silently passing, though it makes `passed` unreachable for typical assemblies with fasteners unless joint confirmation is completed. Confirm product intent before changing.

### 14. Unsupported part severity (`amber` in early branch vs `red` in main branch) — **CANNOT DETERMINE (needs intent check)**
- **File:** `backend/app/simulation/engine.py:830-832` vs `1091-1093`
- **Quoted code:**
  ```python
  # Early branch (no obstacles / empty geometry):
  if not supported and p_verdict != "red":
      p_verdict = "amber"
      reasons.append(sup_note)
  # Main branch:
  if not supported and verdict != "red":
      verdict = "red"
      reason = f"{reason}; {sup_note}"
  ```
- **Reason:** The early branch runs when `ud is None or len(ud["tris"]) == 0 or not placed_ids`; confirm whether a missing-geometry unsupported part is intentionally `amber` or should match the main branch's `red`.

---

## Items Deferred to Frontend / Browser / Desktop Tests (`CANNOT DETERMINE` in this pytest pass)

These were identified statically during code review and should be verified with Vitest, Playwright, or Electron smoke tests before changing code:
- `App.tsx:2737-2749` (`confirmBaseAndAxis` stale closure)
- `App.tsx:1103-1110` (`handleQuickRotateUpAxis` dropping `raw_steps`/`provenance`)
- `App.tsx:1758` (`handleAutoFixSequence` missing `jr.ok` check)
- `App.tsx:2762-2793` (`downloadProjectExport` sending stale/empty `state_hash`)
- `useSimulation.ts:212-233` (fabricating `passed` badge when `dirty`)
- `useSimulation.ts:238-241` (`simulation_job_id` cleared on `done`)
- `CadViewer.tsx:215-260` (swallowing GLB errors) & `340-352` (inverted tool-cone arrow)
- `sheet_renderer.html:321-328, 889-905` (dropped GLBs, missing `catch` in `drainRenderQueue`, no `ev.origin`)
- `desktop/main.js:48-63, 110-115, 151-155` (`waitForHealth`, `selectFolder`, `activate`)
- `pdf3d_exporter.py:338-343`, `interactive_html.py:61-98`, `bom_exporter.py:25-49`, `bom.py:72-147`
