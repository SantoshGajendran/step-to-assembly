# Dynamic Base-to-Top Auto-Sequencer Design
**Date:** 2026-12-02
**Status:** Validated (sections 1-2.4); Addendum (sections 2.5-6) pending review
**Scope:** Replace hardcoded part-number sequencing in `step-to-assembly` with a fully dynamic, geometry- and contact-graph-driven base-to-top auto-sequencer, and generate an A3 landscape assembly manual PDF for `MD3400-1-V2.STEP` matching `MD3400-1-V2_Assembly_Steps.pdf`.

---

## 1. Problem & Goals

Currently, `backend/app/sequence_engine.py` relies on:
- Hardcoded part-number prefixes (`_part_family_priority`) tailored to `MD3400-1-V2.STEP`.
- A fixed `+Y` up-axis assumption (`-centers[i][1]`).
- An unused `contact_graph.json` (`build_contact_graph()` is computed and saved, but never queried during sequencing).
- Naive step slicing (`max_parts_per_step = 8`) that splits identical or symmetric parts across steps.

### Goals
1. **Zero hardcoded part numbers or prefixes**: All sequencing, base selection, role scoring, and step naming must be derived from 3D geometry, bounding boxes, meshes, and contact topology.
2. **Realistic base-to-top build order**: Automatically detect the assembly's up-axis and base unit(s), peel outer/top/unsupported parts first during disassembly, and reverse into a bottom-up, inside-out build sequence.
3. **Concise grouped manual (~8-15 main steps)**: Group same-`part_no` and same-tier components into clean assembly steps, exporting to A3 landscape PDF (`MD3400-1-V2_Assembly_Steps.pdf`).
4. **Backward compatibility**: Preserve existing API contracts and tests (`MD3400-1-V2.STEP`, `Gearbox_Assembly.step`, and C1/C2/C3 flows).

---

## 2. Architecture & Data Flow

### 2.1 Dynamic Up-Axis Detection
- Add optional `up_axis: Literal["auto", "y", "z"] = "auto"` to `ProjectSettings` in `backend/app/models.py` (defaults to `"auto"`, backward-compatible with existing `project.json` files).
- When `"auto"`, determine the primary vertical axis (`Y=1` or `Z=2`) by evaluating:
  1. Which axis has the largest structural flat plate / base footprint normal at the bottom of the bounding box.
  2. Tie-breaker: `+Y` (index `1`), matching OpenCascade/Three.js default convention in this repository.
- All elevation, horizontal footprint, and directional support calculations parameterize the `up_idx` (`1` or `2`) instead of hardcoding index `1`.

### 2.2 Dynamic Base Unit Selection
Score each top-level unit `u` in `tree.children` using normalized geometric features:
- **Bottom proximity**: How close `bbox.min[up_idx]` is to `model_min[up_idx]`.
- **Horizontal footprint & volume**: Cross-sectional area in the horizontal plane (`span_h1 * span_h2`) and `volume_mm3`.
- **Support degree**: Number of neighboring units in `build_contact_graph()` that sit above or rest on `u`.

If `recorded_sequence.base_unit_id` is explicitly set by the user, honor that override; otherwise select the highest-scoring unit as the base. Update `/api/project/{file_hash}/base-suggestion` in `backend/app/main.py` to use this same scoring function.

### 2.3 Geometric Role Classification (Zero Hardcoding)
Replace `_part_family_priority` string matching with a pure geometric classifier `_classify_geometric_role(unit, bbox, model_min, model_max, median_vol, contact_degree)`:
- **`base`**: Selected base unit(s).
- **`outer_panel`**: Thin aspect ratio (`min_dim / max_dim < 0.08`) and positioned near the outer perimeter of the assembly bounding box.
- **`hardware`**: Small relative volume (`volume_mm3 < 0.05 * median_vol`) with high proximity/contact to larger parts.
- **`upright_frame`**: Elongated along `up_idx` (`span_up / max_horiz_span > 1.5`) or spanning multiple elevation bands.
- **`internal`**: Contained within the inner core of the assembly bounding box (not on the outer perimeter).
- **`general`**: Default structural/enclosure component.

All thresholds above (0.08, 0.05, 1.5, perimeter distance) must live in the settings object, not in code.

### 2.4 Directional Support Graph & Disassembly Wavefront
1. Build `adj = build_contact_graph(units, tol_mm=contact_tol_mm)`.
2. Derive directional support edges: unit `A` supports unit `B` if `B in adj[A]` and `B`'s center along `up_idx` is higher than `A`'s center (with `B`'s bottom face at or above `A`'s bottom face).
3. Run the disassembly loop over `active = set(range(n))`:
   - Lock the base unit(s) until `len(active) <= 1`.
   - For each candidate `idx` in `active`:
     - Count **active supported dependents** (`supporters_remaining`: how many active units rest on `idx`).
     - Compute 12-direction swept-ray collision freedom (`_find_collision_free_dir`, preferring outward/upward directions aligned with `up_idx`).
     - Rank candidates by:
       1. `is_collision_free` (True before False)
       2. `supporters_remaining == 0` (unsupported parts removed first)
       3. Geometric removal phase (`outer_panel` & `hardware` -> `internal` -> `upright_frame` -> `base`)
       4. Higher elevation along `up_idx` and greater outward distance from `model_center`.
   - Fallback if no candidate has 0 blockers: pick the candidate with fewest blockers (and lowest `supporters_remaining`).
4. Reverse `disassembly_order` to obtain the base-to-top `assembly_order`.

---

## ADDENDUM (sections 2.5 - 6): to be reviewed

### 2.5 Holder (Support) Rules
Section 2.4 treats support as "touching something lower". This is not enough for parts held from the side (decks on side frames, plates on brackets or ledges). Add:
- **Under-supports**: parts whose contact with P has an upward-facing normal on P.
- **Side-holders**: parts touching P laterally whose elevation range overlaps or encloses P's range.
- **Fastening neighbours**: touching parts with the largest contact area or coaxial hole pairs.
- A part is **grounded** if a chain of holders leads to the base unit(s).
- A part above the base elevation band needs at least `min_holders` placed holders (settings, default 1-2) before it may be placed.
- Holders that hold each other (closed frames) form one group placed together.

### 2.6 Constructive Forward Check
The reverse of the disassembly order must also satisfy, in forward order:
1. Stability: required holders are already placed and the part is grounded.
2. No overlap with placed parts beyond `overlap_tolerance`.
3. A collision-free install path exists against placed parts only (later parts do not exist yet).
Any rule that cannot be satisfied is recorded as a violation (rule, parts) and shown in the UI. The sequencer never loops forever and never ignores a violation silently.

### 3. Step Grouping
- Target about 8-15 main steps (settings: `min_steps`, `max_steps`, `max_parts_per_step`).
- Group by dependency level, geometric role phase and elevation band.
- Never place a part in an earlier step than any required holder.
- Identical parts (same `part_no`, same shape) and mirrored left/right pairs are never split across steps. The step size limit may be exceeded to keep a group together.
- Small hardware that follows a parent part is grouped with the parent step.

### 4. Step Naming
Names are derived only from the dominant geometric roles and elevation band of a step (for example "Base frame", "Upright frames", "Mid deck", "Internal components", "Side panels", "Doors"). No part-number or part-name rules. Names are generated from translatable templates; a user-edited name is never overwritten.

### 5. PDF Output
Generate the A3 landscape manual (`<ModelName>_Assembly_Steps.pdf`) in the existing sheet format: overview sheet with BOM, sub-assembly sheets, main steps (blue = new, grey = installed, red arrows, label pills), completed-assembly sheet and the bottom-right title block. A user's manual or clicked sequence always takes priority over the automatic one.

### 6. Testing & Acceptance
- Unit tests on generated assemblies with random part names: tower/box with posts, rails, a mid deck on the posts, panels and a door; deck held only by side frames; closed frame cycle; identical and mirrored parts; Y-up vs Z-up equivalence.
- Rename test: scrambling all names gives the same structure.
- End-to-end on `MD3400-1-V2.STEP` and `Gearbox_Assembly.step`: step 1 contains the base, no part precedes its holders, no collisions or overlaps, every part appears exactly once, step count within range.
- Deterministic output: stable tie-breaking by geometry, not by name.
- Existing API contracts and tests still pass; the no-hardcode check passes.