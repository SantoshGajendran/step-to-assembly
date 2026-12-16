# Geometric Intelligence Implementation Plan for `step-to-assembly`

> **Objective:** Improve CAD part identification, geometric feature recognition, and assembly sequencing reliability without compromising the existing geometric engine, physical correctness, performance, or backward compatibility.

---

## 1. Scope Control: What to Keep vs. Skip

### Already Implemented in Repo (Verify & Preserve — Do Not Rebuild)
* **Multi-stage collision, swept-path, gravity, and tool-cone checks:** `backend/app/simulation/geometry_checks.py`, `backend/app/simulation/physics_checks.py`, `backend/app/simulation/engine.py`
* **External BOM CSV/TSV/XLSX import & preview:** `backend/app/api/bom.py`
* **Decision logging & deterministic weight scorer:** `backend/app/decision_logger.py`, `backend/app/sequence_scorer.py`, `backend/app/api/ml.py`
* **Token-baseline classifier & override memory:** `backend/app/part_classifier.py`
* **Heuristic fastener-host joint detection:** `backend/app/sequencing/classifiers.py`

### Postponed / Excluded (High Cost, Low ROI for Current Tool)
* **Deep learning (B-Rep GNNs, PointNet, ONNX)** and **Vision-Language Models (VLMs)**
* **Direct PLM/ERP API integrations** (file-based BOM import already covers the workflow)
* **Classical ML training pipeline** (defer until sufficient engineer-confirmed data is accumulated via `decision_logger.py`)

---

## 2. Non-Negotiable Engineering Rules

1. **Inspect before modifying:** Verify actual behavior, schemas, caches, and test coverage of every touched module before editing.
2. **Never mutate original CAD geometry:** Validation and feature extraction must be strictly read-only.
3. **Never overwrite engineer-confirmed data:** Extracted metadata, inferred roles, inferred joints, and similarity matches must never replace user-confirmed `PartMeta`, `role_overrides`, or confirmed `JointSpec` entries.
4. **Never auto-promote uncertain joints:** Inferred mates remain `confirmed=False` with evidence; they must not become hard sequencing constraints automatically.
5. **Preserve backward compatibility:** Existing `project.json` files, cached parse outputs, and API schemas must continue to load cleanly (use optional fields with defaults and bump `PARSER_VERSION` only when needed).
6. **Prototype-level caching:** Compute expensive B-Rep features once per unique `mesh_id` and reuse across all instances and reloads.
7. **One step at a time:** Establish the baseline first, run targeted regression tests after every step, and do not start the next step until the current step passes.

---

## 3. Step-by-Step Implementation & Verification Plan

### Step 0: Module Inspection & Baseline Benchmark (P0 — Before Any Code Changes)
* **Inspect:**
  * Audit `step_parser.py`, `model_checks.py`, `part_classifier.py`, `sequencing/classifiers.py`, `simulation/engine.py`, `simulation/geometry_checks.py`, `simulation/physics_checks.py`, `api/bom.py`, `decision_logger.py`, and `sequence_scorer.py` to confirm which capabilities are production-ready vs. partial.
* **Establish Baseline:**
  * Assemble a fixed benchmark dataset (using `tests/fixtures/*.step` plus representative fixtures covering: simple mechanical components, repeated prototypes, complex assemblies, unnamed parts, open shells / invalid solids, different STEP exporters, parts with holes/shafts/mating faces, and assemblies with known collision & insertion constraints).
  * Record baseline metrics before Step 1:
    * Existing pytest suite pass/fail status
    * Part identification accuracy / per-class recall
    * Collision & sequence validity results
    * Parse + sequence + simulation runtime and peak RAM

---

### Step 1: Geometry, Topology & Transform Validation (P0)
* **Files:** `backend/app/step_parser.py`, `backend/app/model_checks.py`, `backend/app/schemas/cad.py`
* **Implementation:**
  1. **Separate B-Rep & Topology Checks** (per unique `PrototypeShape`, read-only):
     * **B-Rep validity:** `BRepCheck_Analyzer(shape).IsValid()` for invalid topology.
     * **Solid validity:** verify solid structure where solids are expected.
     * **Shell closure:** distinguish open shells from closed shells (do **not** mark every open shell as fatal—surface models can be valid).
     * **Edge validity:** flag disconnected/problematic edges.
     * Report issues by **severity** (`warning` vs. `error`) and **geometry type** rather than treating all findings as fatal.
  2. **Transform Validation** (in `model_checks.py` / `step_parser.py`):
     * Finite values check (no `NaN` or `Inf`).
     * Homogeneous 4x4 bottom-row consistency (`[0, 0, 0, 1]`).
     * 3x3 rotation orthogonality (`||R^T R - I||`) and determinant close to `+1` for rigid rotations (flagging bad scale or reflection).
     * Nested parent-child transform composition verification.
  3. **Schema:** Add optional, default-empty fields to `ModelChecks` in `schemas/cad.py` (e.g., `geometry_warnings`, `transform_warnings`) while preserving existing fields.
* **Verification:**
  * Run `python -m pytest tests/test_pr2a_parser_and_upload.py tests/test_critical_fixes.py -q`.
  * Add unit tests for: valid open shell (reported as warning, not fatal), invalid solid, non-orthogonal/reflected transform, `NaN` transform, and nested assembly transforms.

---

### Step 2: STEP XCAF Metadata Extraction (P1)
* **Files:** `backend/app/step_parser.py`, `backend/app/schemas/cad.py`, `backend/app/schemas/project.py`
* **Implementation:**
  1. **Enable STEP Reader Modes Before `Transfer(doc)`:**
     * Verify exact method availability in the project's installed `OCP` version (`SetNameMode(True)`, `SetColorMode(True)`, `SetPropsMode(True)`, `SetMatMode(True)`, `SetGDTMode(True)`, `SetLayerMode(True)`).
  2. **Resolve Labels & Materials:**
     * Query `XCAFDoc_DocumentTool.MaterialTool_s(doc.Main())` and resolve material definitions and their associated product/occurrence labels.
     * Extract when present: **product name**, **product description**, **product revision**, **material name**, **material density**, and **original metadata source**.
  3. **Respect Occurrence vs. Prototype Scope:**
     * Do **not** force all metadata onto `PrototypeShape`; material and description may belong to a product definition or occurrence (`AssemblyNode`).
     * Store extracted fields separately from engineer-confirmed `ProjectSettings.part_metadata` (`PartMeta`) and use them only as non-overwriting fallback evidence.
* **Verification:**
  * Run `python -m pytest tests/test_m1_import.py tests/test_phase3_inputs_and_revb.py -q`.
  * Test with STEP fixtures both with and without embedded XCAF material/description attributes, verifying backward compatibility and that user-edited `PartMeta` is never overwritten.

---

### Step 3: Standard Designation Parsing & Explainable Classification (P1)
* **Files:** `backend/app/part_classifier.py`, `backend/app/schemas/cad.py`
* **Implementation:**
  1. **Separate `part_type` and `assembly_role`:**
     * Keep physical component category (`part_type`, e.g., `bearing`, `bolt`, `shaft`) distinct from sequencing role (`assembly_role`, e.g., `fastener`, `inner`, `upright`).
  2. **Context-Aware Standard Designation Parser:**
     * Add deterministic patterns (e.g., `DIN912`, `ISO4762`, `DIN125`, `DIN934`, `BRG_6205`, `SHAFT_001`) before `_TOKEN_ROLE_KEYWORDS` fallback.
     * Avoid blind numeric matching (e.g., `BRG_6205` = strong bearing evidence; bare `6205` = weak/possible bearing designation; `PART_6205` = ambiguous).
     * Preserve priority order: `explicit_exact` > `explicit_prefix` > `override_memory` > `standard_designation` > `token_keyword` > `default_inner`.
  3. **Explainable Evidence & Rule-Based Confidence:**
     * Use clearly labelled heuristic confidence tiers/scores (no uncalibrated fake probabilities).
     * Return/attach `part_type`, `assembly_role`, `source`, `confidence_tier`/`score`, `confirmed`, and `evidence: list[str]`, keeping `predict_role_token_baseline(...)` backward-compatible.
* **Verification:**
  * Run `python -m pytest tests/test_v1_step3_classifier_and_fasteners.py tests/test_phase6_logger_and_baseline.py -q`.
  * Add tests for `DIN912_M6x20`, `BRG_6205`, bare `6205`, `PART_6205`, `SHAFT_001`, and verify explicit `role_overrides` always win.

---

### Step 4: Prototype-Cached B-Rep Face & Feature Analysis (P1)
* **Files:** New `backend/app/cad/brep_features.py`, integration hook in `backend/app/step_parser.py` (or lazy cache keyed by `mesh_id`)
* **Implementation:**
  1. **Unit Normalization First:**
     * Ensure STEP length units are normalized to `mm` before computing `mm2` / `mm3` measurements.
  2. **Independent Module, Cached by `mesh_id`:**
     * Implement feature extraction in `backend/app/cad/brep_features.py` (not inside `step_parser.py`), cached per unique `mesh_id` and persisted across reloads.
  3. **Extracted Features per Prototype:**
     * `surface_area_mm2` and face-type histogram (`plane`, `cylinder`, `cone`, `torus`, `sphere`, `other`).
     * **Cylindrical features:** cylinder radius, cylinder axis, axial extent, internal vs. external evidence (derived from topology, adjacent faces, and solid/surface orientation—not from cylindrical surface alone), and hole depth (through-hole vs. blind-hole where determinable).
     * **Planar features:** planar face area, normal clusters, and offsets for potential mating surfaces.
     * **Adjacent face relationships** for basic topological context.
* **Verification:**
  * Run `python -m pytest tests/test_v1_step1_autofix_and_cache.py -q`.
  * Add unit tests on `tests/fixtures/*.step` verifying unit-normalized areas, face-type counts, hole vs. boss/shaft distinction on known geometry, and cache hit behavior across repeated instances.

---

### Step 5: Evidence-Based Mate & Joint Inference (P1)
* **Files:** `backend/app/schemas/sequencing.py`, `backend/app/sequencing/classifiers.py`
* **Implementation:**
  1. **Extend `JointSpec` Safely:**
     * Add optional `confidence: float = 0.0` (heuristic score) and `evidence: list[str] = Field(default_factory=list)`, keeping `confirmed: bool = False` intact.
  2. **Spatial Candidate Filter:**
     * Use broad-phase AABB / spatial index filtering before feature matching so joint inference never compares all faces across all parts (`O(N^2 * F^2)`).
  3. **Correct Normal & Direction Transforms:**
     * Rotate directions/normals with `R` for rigid transforms, and use inverse-transpose `(M^-1)^T` for general affine transforms.
  4. **Multi-Signal Mate Matching (in `_detect_joints_from_geometry`):**
     * **Coaxial relationships:** check axis angular difference, axis-to-axis distance, radius compatibility, axial overlap, component distance, and internal/external surface evidence.
     * **Planar relationships:** check opposing normals, plane separation, projected face overlap area, contact area, and `fit_tolerance_mm` clearance.
  5. **Strict Separation:**
     * Coaxial or opposing planar alignment produces an inferred joint (`confirmed=False`) with `evidence`—never an automatic hard sequencing constraint and never overwriting user-confirmed `existing_joints`.
* **Verification:**
  * Run `python -m pytest tests/test_auto_smart_sequencing.py tests/test_phase2_strategy_conformance.py -q`.
  * Add tests for coaxial hole-fastener / shaft-bearing mates, opposing planar mates, non-mating aligned parts (rejected by distance/overlap/radius), and preservation of user-confirmed joints.

---

### Step 6: Shape Similarity Retrieval (P2)
* **Files:** `backend/app/cad/brep_features.py`, `backend/app/part_classifier.py`
* **Implementation:**
  1. **Rich Transform-Invariant Fingerprint:**
     * Sorted bounding-box dimensions, `volume_mm3`, `surface_area_mm2`, normalized face-type histogram, hole-count and hole-diameter signatures, and principal inertia values.
  2. **Confirmed-Only Reference Pool + Strict Gating:**
     * Match **only** against engineer-confirmed reference classifications.
     * Require both a minimum similarity threshold **and** a minimum margin between the best and second-best candidate.
  3. **Separate from `override_memory`:**
     * Keep shape similarity strictly separate from `override_memory`: return matches as reviewable suggestions (`source="shape_similarity"`, `confirmed=False`), never as automatic overrides.
* **Verification:**
  * Add tests where a confirmed part is renamed or unnamed: verify similarity suggestion triggers with `confirmed=False`, ambiguous near-ties are rejected by the margin check, and `override_memory` remains untouched.

---

### Step 7: Final Release Gate — Regression, Accuracy & Performance (P0/P1)
* **Verification:**
  1. Run the full test suite: `python -m pytest -q`.
  2. Re-run the Step 0 benchmark dataset and compare against the recorded baseline:
     * Part identification accuracy & per-class recall
     * Joint inference precision, recall, and false-positive rate
     * Collision & insertion-path consistency (zero regressions)
     * Assembly sequence validity
     * Total processing time and peak memory
  3. Confirm backward compatibility with existing cached projects and STEP files.
