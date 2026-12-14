# Mounting Tree + Cross-Edges — Revised Implementation Plan

## Goal

Add an opt-in, explainable mounting-tree sequence strategy without replacing the existing STEP hierarchy, solver, or physical validation. The tree represents a preferred primary parent for assembly explanation and traversal. Cross-edges represent additional install-before dependencies that do not fit in a tree.

The existing strategy remains the default until comparative tests show the new strategy is at least as safe and useful.

## Non-Negotiable Product Rules

- Every named strategy has a distinct, measurable optimization objective. Its objective applies at every choice among candidates that meet the hard constraints; a cosmetic selector or alias is not a strategy.
- Strategy preference never overrides confirmed precedence, required support, geometry validity, collision/clearance, locked steps, or complete part coverage.
- If hard requirements leave no order that honors the selected objective, stop with an explicit conflict. Never silently substitute another strategy, mark a blocked move as clear, or report the requested strategy as successful.
- Different strategies need not produce different orders when constraints leave only one feasible order. The selected objective must still be reported as applied or not honored.
- “Generated,” “validated,” “simulated,” and “build verified” are separate statuses. No CAD workflow can guarantee a perfect real-world build; report only the checks actually completed and their assumptions.

## Terms and Deterministic Metrics

- **Scheduling unit:** one item in the effective units list after granularity, suppression, and partial-subassembly expansion. Order fingerprints use these stable unit IDs.
- **Hard-feasible candidate:** a unit whose confirmed/hard predecessors are placed, whose explicit support requirements are met, whose geometry is available and valid, and whose insertion path passes configured collision checks. Heuristic support uncertainty is surfaced as a warning, not silently turned into a fixture requirement.
- **Build axis:** normalized configured build axis; if absent, derive from the configured up axis. Return the effective vector and whether it was configured or derived.
- **Axis coordinate:** dot product of a unit's world-space bounding-box center and the effective build axis, in millimetres. Quantize with effective contact tolerance; ties use raw coordinate, instance path, then unit ID.
- **Support layer:** anchor has layer zero; another unit has one plus the maximum layer of its hard support predecessors. If no supported path exists, mark unresolved instead of inventing physical support.
- **Containment depth:** number of distinct active units that geometrically enclose a unit according to existing enclosure analysis. It is heuristic and not proof of installation access.
- **Exposure score:** versioned result of the existing exposure calculation, normalized to [0,1]; lower is preferred by Exposure Peel. Record the algorithm version. Missing/non-finite values are evaluation failures, never silent zeroes.
- **Order fingerprint:** hash of ordered scheduling-unit IDs. A separate step-layout fingerprint also includes step boundaries and grouping.

## Current Project Baseline

The implementation must build on existing code rather than duplicate it:

- `sequence_engine.py` already builds and mesh-refines the contact graph, then shares a solver context across sequence strategies.
- It already computes gravity support, fastener candidates, sequence constraints, a `PrecedenceDAG`, collision diagnostics, blocking SCCs, and two-segment route proposals.
- `simulator.py` already fails closed on missing/corrupt geometry, and its state hash includes the serialized `JointSpec` payload. Tests cover missing meshes and joint-state invalidation.
- Auto-record has an 18-second strategy race, locked-prefix/suffix handling, and a multi-rung diagnostic/repair flow; the current race's early-stop behavior must be audited and corrected before describing it as a comparison.
- The frontend already clears simulation results when project settings, steps, or geometry change. New tree and validation state must be invalidated with the same state identity.

Before adding code, keep these existing guarantees and add only missing tests. `fastener_order` belongs in the mounting-tree/sequence-generation state hash. Do not invalidate an otherwise identical physical simulation report solely because a generation preference changed unless the simulator begins using that preference.

## Graph Contract

1. A graph node represents exactly one active scheduling unit in the effective `units` list (top-level units or expanded leaves). Every active unit appears exactly once.
2. `root_unit_id` is the selected anchor. It is an output step unless an already-preserved prefix contains it; it must not be implicitly treated as installed.
3. `parent_unit_id` describes the selected primary assembly relationship. A tree strategy schedules the parent before its child. `parent_reason` and confidence describe why the relationship was chosen; contact alone is heuristic, not proof of a physical joint.
4. A cross-edge is directed `before_unit_id -> after_unit_id`, meaning the first unit must be installed before the second. Preserve its source (`support`, `fastener`, `tool_cone`, `collision`, or `user`) and whether it is confirmed. Do not silently drop cycles or turn them into simultaneous assembly.
5. Multi-host joints and secondary gravity supports become cross-edges only when their evidence and confidence are explicit. Do not infer a fixture requirement from `gravity_supported == false`; report it as unresolved until a concrete fixture operation is modeled.
6. Disconnected nodes may be attached to the root for display/traversal with `parent_reason = "fallback"`, but that synthetic parent is not a physical support assertion. Emit a warning and mark the node unsupported.
7. Tree order is a candidate only. Validate it through the existing sequence validator/repair flow; preserve locked steps and surface unresolved cycles or physical blockers.

## Phase 0 — Baseline and Cache Identity

- Confirm existing missing-geometry fail-closed behavior and full `JointSpec` hashing; do not reimplement either.
- Add a versioned mounting-tree state hash over effective unit IDs/leaf IDs, transforms or geometry signature, anchor, up/build axis, tolerance, custom subassembly overrides, role overrides, joints, sequence constraints, fastener order, and builder version.
- Reuse `_get_cached_solver_context`. Do not add a second mesh/contact cache until profiling demonstrates a need.
- If adding persistent contact-score caching later, key it by a geometry/transform signature and algorithm version, not only file hash, unit IDs, and axis.

## Phase 1 — Typed Tree Builder

- Add `MountingTree` and `MountingTreeNode` models and extend `PrecedenceEdge` with a backward-compatible `edge_kind`.
- Build the tree from the post-split effective units and existing solver context.
- Resolve the anchor using the existing anchor-selection helper.
- Use confirmed joint relationships first, then support-DAG holders, then refined contact adjacency. Use stable IDs/instance paths for deterministic ties.
- Emit secondary support/joint relationships as cross-edges. Keep heuristic fastener detections advisory unless confirmed.
- Use the existing directional blocking SCCs for diagnostics only. Do not contract proximity clusters into macro-nodes.
- Validate graph invariants: one root, all active units represented once, valid parent references, no parent cycle, no self-edges, and explicit warnings for unresolved cross-edge cycles.

The initial implementation uses existing refined adjacency as contact evidence; it does not claim that an overlap score is a measured contact area.

## Phase 2 — Opt-In Tree Linearizer

- Add `mounting_tree_dfs` and `mounting_tree_bfs` as explicit choices across `ProjectSettings`, API request models, backend strategy dispatch, TypeScript types, and both strategy selectors.
- A ready unit must have its parent and all active hard incoming dependencies placed. The root is a special ready node.
- Honor `remaining` and `selection` modes, locked prefix/suffix steps, and post-split units. Never rewrite a locked step to make the tree fit.
- Keep hard cross-edge endpoints in separate steps when required. Reuse existing step materialization and collision splitting where possible.
- Run the result through the existing `diagnose_and_fix_sequence`; keep its locked-step and rollback guarantees.
- Initially expose these strategies as explicit opt-ins. Do not add them to the timed auto-strategy race or change initial import defaults until benchmarked.

## Phase 3 — API and UI

- Return the tree and its state hash through auto-record metadata and the relevant project response; do not leave it only in an engine-local result dictionary.
- Keep `PrecedenceDAG` and `MountingTree` derived from the same validation state. Clear both when their state hash changes.
- Add a read-only Mounting Tree view that distinguishes the physical mounting tree from the imported STEP hierarchy, shows parent reason/confidence, fallback warnings, and cross-edge sources.
- Guard async tree/validation responses with request tokens or state hashes so stale responses cannot overwrite current settings.
- Defer branch insertion, drag/drop violation styling, override acceptance, fixture operations, and any automatic simulator-feedback loop until the read-only tree and opt-in sequence behavior are validated.

## Phase 4 — Verification

Backend tests:

- Root handling and complete one-to-one coverage of active unit IDs.
- Parent-first ordering, confirmed joint/support cross-edges, and no silently dropped cycles.
- Deterministic output under symmetric geometry and stable IDs.
- Disconnected fallback warnings; missing or suppressed units are not accidentally scheduled.
- `remaining`/`selection` behavior with locked prefixes/suffixes and partially sequenced subassemblies.
- Existing diagnostic/repair flow still runs, and locked steps remain byte-for-byte unchanged.
- Cache invalidation for each field that affects the tree; contact-cache invalidation after changed geometry transforms.
- Each selectable strategy is exercised against fixtures designed to expose its ordering priority. Compare the unit-order fingerprint before and after repair; assert different outputs only where the fixture makes different valid orders possible. Strategies are allowed to converge when hard constraints or geometry require it.
- Test strategy behavior with confirmed and unconfirmed joints, both fastener-order settings, all profiles, each granularity, and `full`, `remaining`, and `selection` modes.
- Include blocked-path, incomplete-geometry, unresolved-cycle, and locked-prefix cases. A solver must not report a collision-blocked candidate as physically clear.
- Test the Auto candidate budget and result: every candidate actually evaluated must have a score; untried candidates must not be implied to have lost; ties must resolve deterministically.

Strategy-discrimination fixtures (each must have at least two hard-feasible complete orders):

- Bottom-Up vs Axial Stack: support-layer ordering and axis-coordinate ordering intentionally disagree.
- Inside-Out vs Exposure Peel: a deeply contained unit has a higher exposure score than a shallow unit, so enclosure depth and exposure priority disagree.
- Line Sweep: two feasible orders differ in the selected axis coordinate; reversing the signed axis reverses that preference.
- Sub-assembly First: two valid subassemblies and a loose unit can be grouped in more than one valid order; verify group completion without crossing hard edges.
- Reverse Disassembly: a feasible removal path and its reversed installation order differ from each forward strategy's preferred order.
- Beam Search: greedy best-first choice is a dead-end or worse complete path while another beam branch completes with better shared score; verify bounded search finds the latter when within budget.
- Mounting DFS vs BFS: a root with at least two branches of unequal depth makes branch-first and layer-first traversal observably different.
- Auto: controlled candidate scores include a clear winner, a tie, a timeout, a failure, and no hard-valid candidate.

Common invariants for every fixture and strategy:

1. Output covers every active unsuppressed leaf exactly once; no unknown, duplicate, or omitted unit.
2. All hard edges are respected, and no same-step grouping hides a required before/after edge.
3. Locked steps remain byte-for-byte identical; active units do not precede their locked prerequisites.
4. No geometry failure or blocked move is classified as physically clear. Unchecked paths are represented as unchecked.
5. Same inputs and algorithm version produce the same order, metrics, and status.
6. The chosen strategy's primary key is minimized/maximized as specified over the available hard-feasible alternatives. If it is not, the output status is not-conformant and names the overriding hard constraint or repair.

API/frontend checks:

- Tree serializes through auto-record metadata and is cleared on state-hash changes.
- Both explicit strategies are accepted by the API and displayed consistently.
- Older saved project payloads remain valid with defaults for newly added fields.
- Auto-Record, Validate, Simulate, and export readiness must display distinct states. A completed generation job is not represented as a successful validation or a verified build.
- When a requested strategy is repaired into a different order, show the final order and its diagnostics; do not imply the original strategy priorities were preserved.
- An identical final order from two strategies is valid. Show the resulting order/summary rather than promising every menu option must produce a unique sequence.

## Phase 5 — Repair Strategy and Build-Readiness Issues

Implement in this order; keep the existing default and avoid claiming that a CAD-derived sequence guarantees a perfect physical build.

### 5.1 Make option semantics truthful

- Every selectable ordering strategy must have a unique, measurable primary objective and a deterministic tie-break. Do not ship duplicate aliases as separate strategies. Distinct strategies may produce the same order when the feasible set has one order or their priorities happen to agree; uniqueness means a distinct optimization rule, not guaranteed different output for every assembly.
- Apply the selected objective at every decision among feasible candidates. Hard precedence, confirmed joints, support, geometric clearance, locked steps, and complete part coverage are non-negotiable safety constraints. If they leave no sequence that also honors the selected objective, stop with an explicit strategy-conflict/infeasible result; never silently relax constraints, fall back to another named strategy, or claim the requested strategy succeeded.
- The UI and result must state the strategy's primary objective, its effective parameters, and any safety constraint that overrode a preference. Add fixtures where each objective actually changes the order when alternatives exist; if an implementation cannot demonstrate its distinction, revise or remove the option rather than presenting a cosmetic choice.
- Use the following distinct contracts. Apply the primary key lexicographically among hard-feasible candidates; tie-breakers are deterministic. These priorities never become soft costs that can defeat a hard gate.

  | UI strategy | Unique primary key and tie-breaks |
  | --- | --- |
  | Auto (Best) | Meta-selector, not an order heuristic. Compare the declared candidates under the shared budget; choose by common hard-validity gates, unresolved warnings, effort, step count, then stable strategy ID. If candidates were skipped, label the result “best evaluated,” not “best overall.” |
  | Beam Search | Bounded search over alternative hard-feasible partial orders. Start with the existing beam width 4 and 6,000 candidate-check cap; benchmark before changing. At each depth rank states by accumulated shared effort tuple, then deterministic lower-bound estimate for remaining units, then stable unit-ID path. Only complete, covered orders can succeed; disclose search truncation. |
  | Bottom-Up | Ascending support-layer first; then profile phase, ascending axis coordinate, instance path, and unit ID. |
  | Inside-Out | Descending containment depth; then profile phase, ascending exposure score, instance path, and unit ID. |
  | Reverse Disassembly | Repeatedly remove a currently removable unit from the completed assembly, requiring a collision-clear path. Rank by descending outside-access/exposure, then profile phase and stable ID. Reverse the complete removal order for installation; never substitute a forward-greedy order. |
  | Exposure Peel | Ascending exposure-score bands using the configured margin; then profile phase, support-layer, axis coordinate, and stable ID. Return each unit's score and band. |
  | Line Sweep | Ascending coordinate bands along the selected or explicitly derived axis; within a band use profile phase, then contact-graph adjacency to the previous unit, then stable ID. Axis sign is part of the strategy settings. |
  | Sub-assembly First | Select real STEP or explicitly user-defined subassembly groups and complete eligible internal units in deterministic support-layer, axis, profile-phase, and stable-ID order before unrelated groups, then loose units. Visit groups by hierarchy path then stable group ID. Group membership must not be inferred from proximity. Report when granularity cannot represent the group. |
  | Axial Stack | Ascending axis-coordinate bands first; then profile phase, support-layer, and stable ID. Unlike Bottom-Up, support layer is only a tie-break after position. |
  | Mounting Tree (Bench / DFS) | Among hard-feasible nodes, choose lexicographically by root-to-node child-index path, finishing a child branch before taking the next sibling; sibling order is stable ID. Category profile does not affect traversal. |
  | Mounting Tree (Layer / BFS) | Among hard-feasible nodes, choose ascending mounting-tree depth, then root-to-node child-index path, then stable ID. Category profile does not affect traversal. |

- These definitions are intentionally distinct. If a pair cannot be distinguished on a fixture with at least two valid orders, refine or remove/merge that strategy before claiming it is implemented.
- Sub-assembly First treats a group as complete only when all its active units are scheduled. If an external hard prerequisite or locked suffix prevents completion, honor the prerequisite/lock and report the group objective as not honored; never move the prerequisite later to make the group appear complete.
- `Auto` is never an implicit fallback to Reverse Disassembly. For `full`, `remaining`, and `selection`, it evaluates the declared candidate set under budget or returns a clearly named explicit fallback only after user confirmation.
- Version Auto's candidate set. Exclude Auto itself; include only strategies that pass their conformance checks. Allocate a shared wall-clock budget fairly across candidates and enforce solver work/check caps. Report actual elapsed time and termination reason. A time-limited comparison cannot claim a winner over untried candidates.
- Score every candidate with the same hard gates: active-unit/leaf coverage; duplicates or missing units; hard precedence and confirmed support; geometry availability; collision/clearance; locked-step preservation; and final diagnostics. A heuristic support uncertainty is a warning/unresolved issue, not an invented physical fixture requirement. Reject candidates failing a hard gate. Rank survivors lexicographically by unresolved errors, unresolved warnings, phase inversions, fixture flips, loose rehandling, tool changes, step count, final order fingerprint, then stable strategy ID.
- Use the exact complete-candidate comparison tuple `(hard_gate_failures, unresolved_errors, unresolved_warnings, phase_inversions, fixture_flips, loose_rehandling, tool_changes, step_count, final_order_fingerprint, strategy_id)`. `hard_gate_failures` must equal zero for a rankable candidate. Document the source and units of each metric; do not add unversioned weights that can silently change ordering.
- Beam partial states use a versioned lexicographic score: hard-gate violations (invalid states are pruned), accumulated effort components, a deterministic remaining-work estimate, and stable path. Compare complete beam outputs with the common complete-candidate tuple, not the partial score.
- Record raw and final order fingerprints, each strategy's objective metrics, and repair changes. Repairs may reorder only when needed for hard validity. If the requested objective is then not honored, mark `strategy_not_honored`; do not present it as a successful run of that strategy.

### 5.2 Make shared settings apply consistently

- Implement this applicability contract. A setting that is not applicable must be disabled or explicitly labeled “not used by this strategy”; do not silently accept and ignore it.

  | Setting | Required behavior |
  | --- | --- |
  | Anchor | All strategies use the same validated anchor as the root/base. If the requested anchor is missing or ambiguous, stop or request a deliberate fallback; return the resolved anchor and reason. |
  | Confirmed joints / hard before rules | Every strategy honors the same directed prerequisites. Conflicting cycles are errors, never converted into grouping or dropped edges. |
  | Support and collision | All strategies use common geometry and support gates. A strategy may rank only among candidates that pass these gates. |
  | Role overrides / category profile | Apply only to documented secondary priorities and tie-breaks; never outrank the strategy's primary key or a hard gate. Return the effective role/phase per unit. |
  | Fastener order | `after_host`: require the confirmed host prerequisite, then schedule the fastener at the earliest feasible point. `batch_end`: defer eligible fasteners until no eligible non-fasteners remain, without violating prerequisites, tool access, support, or closure. If impossible, report conflict. |
  | Line axis | Used by Line Sweep only; show the effective signed axis. Disable or label not applicable for other strategies. |
  | Exposure band margin | Used by Exposure Peel only; clamp to the documented range and return the effective value. |
  | Granularity | Resolve units before strategy generation and fingerprinting. Never merge partially sequenced leaves into a duplicate unit. |
  | Subassembly grouping | Sub-assembly First uses actual STEP groups or explicit user groups only. Other strategies may respect a hard user keep-together constraint, but must not claim to optimize subassembly-first behavior. |
  | Locked steps | Exact immutability and precedence boundaries apply to every strategy. A selected range that cannot satisfy them is infeasible; do not rewrite locks. |

- Resolve category/profile phases with the existing profile classifier, then apply explicit role overrides. Use the resulting phase only at these tie-break positions:
  - Bottom-Up: after support layer, before axis coordinate.
  - Axial Stack: after axis coordinate, before support layer.
  - Inside-Out: after containment depth, before exposure.
  - Exposure Peel: after exposure band, before support layer.
  - Line Sweep: after coordinate band, before local adjacency.
  - Beam Search: only as a documented term in the versioned shared partial-state score, after hard-validity estimates.
  - Reverse Disassembly: only as a tie-break between equally removable candidates with equal clearance/exposure rank.
  - Sub-assembly First: only within the selected actual group, after its group priority and before stable-ID tie-breaks.
  - Mounting Tree DFS/BFS: not applicable to traversal order; disable or label the profile control as not used.
- `generic` phase is neutral. Record the effective phase map and classifier version in run provenance so a changed classifier cannot make an old run appear conformant under a new definition.
- Treat inferred/unconfirmed joints as advisory. In Beam Search, only confirmed joint fasteners may create hard fastener gates; preserve confirmed host/mate constraints and check both `after_host` and `batch_end` behavior.
- Keep category profiles as soft ordering hints unless explicitly confirmed by a user constraint. They must never override geometric clearance, support, or hard precedence.

### 5.3 Separate generation, validation, simulation, and readiness

- Keep an explicit state machine: `not_generated -> generated -> validating -> valid|needs_review|invalid -> simulating -> simulated_green|simulated_amber|simulated_red|simulation_incomplete`. A job's HTTP `done` means only that the requested work finished; it must not imply a green state.
- Preserve separate artifacts for raw generated order, repaired/normalized order, final validation, and full-resolution simulation. Store diagnostics and changes at each transition; never overwrite the raw candidate with a repaired order without retaining provenance.
- After generation, verify one-to-one coverage of all active unsuppressed leaves, no duplicates, valid unit references, and a complete step layout. After repair, rerun the same coverage and hard-constraint checks on the final order.
- A sequence is “build verified” only when the simulator has completed for the exact current sequence and relevant settings/geometry state, all required geometry checks completed, and verdict is green. Amber, red, missing/corrupt geometry, incomplete checks, stale hashes, or unresolved hard diagnostics are never verified.
- Keep export readiness separate from build verification. Existing warning acknowledgement may permit documentation export, but must not convert warnings or an amber/red simulation into a green/build-verified status.
- Reuse state hashes and request tokens so changing geometry, steps, joints, or simulation-relevant settings invalidates stale validation/simulation outcomes. Generation-only preferences should not invalidate physical simulation unless they affect the simulated state.
- Explain the limits of the simulator: green means the modeled checks passed under current geometry, tolerances, and assumptions; it is not an unconditional guarantee of real-world fit, fastening, tooling, fixture support, or safety.

#### Common candidate scoring contract

1. Reject malformed, incomplete, duplicate, or uncovered candidates.
2. Reject hard precedence, confirmed-joint, locked-step, explicit-support, or collision violations. Geometry unavailable/incomplete means “not verifiable,” not pass. Heuristic support uncertainty remains an explicit warning.
3. Among hard-valid candidates, rank lexicographically by unresolved errors, unresolved warnings, phase inversions, fixture flips, loose rehandling, tool changes, step count, final order fingerprint, then stable strategy ID.
4. Preserve candidate-specific objective metrics separately from this shared ranking. A shorter sequence cannot outrank a candidate with fewer hard issues.
5. Run the final selected sequence through the full-resolution simulator. For Auto, if the top-ranked candidate fails a hard simulation gate and budget remains, evaluate the next ranked candidate; otherwise return the best checked candidate as not build-verified. Never claim an unchecked candidate is better.

#### Budget and progress contract

- Keep the current 18-second Auto search budget as an initial ceiling for sequence generation only; benchmark and revise it before release. It does not include UI polling and does not mean simulation is limited to 18 seconds.
- Divide the remaining generation budget into equal candidate time slices using the versioned candidate set. Enforce cancellation/time checks within solvers. Record `started`, `completed`, `timed_out`, `failed`, or `skipped` and reason for every candidate.
- A candidate that timed out, produced a partial order, or did not finish common validation is not rankable. If comparison is incomplete, label the result “best evaluated (N/M)” and list excluded candidates.
- A manually selected non-Auto strategy gets its own bounded runtime/work cap from benchmark data. On cap exhaustion it reports incomplete/failure; it does not return a partial sequence as a successful result.
- Progress reports the current stage and candidate, not a misleading percentage that implies all candidates were or will be evaluated.

### 5.4 Strategy-specific correctness fixes

- **Auto:** build a versioned eligible-candidate list; support every operation mode; apply equal search budget; retain per-candidate trace/status; choose only from complete candidates passing common hard gates. If no such candidate exists, return an explicit failure with diagnostics.
- **Beam Search:** only confirmed joints create hard fastener gates; honor fastener ordering and hard constraints in every beam state; deduplicate equivalent states using placed-unit set plus relevant order/step state; ensure truncation cannot return a partial order as success.
- **Bottom-Up / Axial Stack:** share the same effective axis and quantization, but test support-layer-first vs coordinate-first contracts explicitly.
- **Inside-Out / Exposure Peel:** compute metrics from the same geometry state, version them, validate finite range, and keep containment depth distinct from exposure score.
- **Reverse Disassembly:** retain removal-path feasibility and reverse only a complete removal order. Honoring profile/fastener preferences cannot invalidate the clearance rationale; unsupported controls are disabled with explanation.
- **Line Sweep:** resolve and report axis sign, coordinate frame, tolerance bands, and local-adjacency tie-break. Axis updates invalidate generation state.
- **Sub-assembly First:** map actual STEP/user group membership at both units and leaves granularity; reject overlapping or incompatible groups explicitly rather than silently flattening them.
- **Mounting Tree DFS/BFS:** use exactly the same hard prerequisites as other strategies; make stable sibling ordering, active-prefix/suffix handling, and cross-edge constraints part of traversal; tree traversal preference is reported as not honored if diagnostics must alter it.
- **All strategies:** use confirmed joints as hard constraints, unconfirmed detections as advisory, the same hard-validity gates, deterministic tie-breaking, complete coverage, and explicit outcomes on infeasibility.

### 5.5 Preserve the selected strategy end-to-end

- At job start, capture an immutable run specification: request ID; requested strategy or Auto; resolved strategy; algorithm version; objective metric version; parameter values; profile; fastener order; granularity; mode; effective anchor; constraints/joints; and input state hash. The running job must not read mutable frontend settings after submission.
- Return and persist provenance beside the recorded sequence: run specification, candidate outcomes, raw and final order/step-layout fingerprints, objective metrics, repair diff, `strategy_honored` state/reason, validation result/hash, simulation result/hash, and timestamps. Older saved projects use explicit `unknown/legacy` provenance.
- Use one canonical final ordered sequence snapshot. Save, playback, timeline, validation, simulation, export, readiness, and reload all consume that snapshot and its selected source. No consumer may regenerate a sequence or silently substitute automatic/recorded steps.
- Bind validation and simulation to canonical sequence fingerprint plus geometry and simulation-relevant settings hashes. Bind strategy conformance additionally to the full run-specification hash. Reject stale async responses and stale saved reports.
- A manual order edit preserves the original run as provenance but sets strategy conformance to `modified`; it invalidates validation/simulation/readiness for the edited state. Re-validation may validate the manual order but must not restore the claim that it still follows the original strategy.
- On conflict (including locked prefix/suffix), return the specific units, edges/rules, and cause. The user can preserve constraints and select another strategy, edit constraints/locks, or cancel. Never auto-switch.
- Show strategy-conformance independently from physical verification: an honored strategy may have unresolved physical issues, and a manually edited order may simulate green without being conformant to its originating strategy.

#### Required state transitions

1. `request accepted`: freeze settings; compute input and run-spec hashes.
2. `generating`: run only the requested strategy or the versioned Auto candidate set; expose progress and candidate status.
3. `generated`: require complete unique coverage; store raw sequence and fingerprint.
4. `repairing`: invoke shared repair under the invariant that hard constraints remain immutable; store repair diff.
5. `validating`: run final coverage, precedence, support, and collision checks against final order; bind result to final fingerprint.
6. `ready for simulation`: only if final validation has no hard failures and geometry checks are complete. Otherwise mark `needs_review` or `invalid`.
7. `simulating`: use the exact final order and settings snapshot.
8. `simulated`: bind verdict to the exact final state; only green plus complete checks may be called build verified.
9. `persisted/exported`: export selected sequence source and exact fingerprint; retain verification status and limitations in UI/report.

Any state change invalidates all downstream states whose hashes depend on it. Cancellation, timeout, malformed output, or incomplete checks is an explicit terminal status, never success.

## Phase 6 — Implementation and Release Gates

Implement in small gated increments; do not combine solver redesign with UI redesign in one release.

### Gate A — Freeze contracts and baseline

- Confirm the effective units/geometry/settings source and existing API/state identities.
- Produce representative synthetic and project fixtures; capture current outputs for regression comparison.
- Finalize metric versioning, strategy candidate list, per-strategy applicability matrix, and budget constants from measured runtime.
- Exit only when each strategy has a unique objective, deterministic tie-breaks, a discriminating fixture, and a stated infeasibility behavior.

### Gate B — Common sequencing contracts

- Add shared hard-feasibility checks and final coverage verification.
- Correct confirmed-joint semantics and fastener-order handling.
- Correct Auto's mode dispatch, candidate status handling, ranking, budget reporting, and all-candidate failure path.
- Add raw/final order fingerprints, strategy objective metrics, and repair diffs to API response.
- Exit only when every strategy passes common invariants and no blocked/incomplete result has success status.

### Gate C — Individual strategy conformance

- Implement or revise each primary ordering key and tie-break as defined in Phase 5.1.
- Ensure profile/role/axis/exposure/granularity settings match the applicability matrix.
- Run strategy-discrimination fixtures and record objective metrics before and after repair.
- Exit only when every strategy either honors its objective or visibly reports why it cannot; remove/merge any strategy that cannot demonstrate a distinct objective.

### Gate D — End-to-end identity and provenance

- Persist immutable run specification and sequence provenance, with backward-compatible loading.
- Thread canonical final sequence snapshot through save/reload, playback, timeline, simulation, readiness, and both export paths.
- Bind every async result to request and state hashes; prove stale results are discarded.
- Exit only when save/reload and every consumer preserves identical sequence and step boundaries.

### Gate E — Build-readiness UX

- Implement the explicit state machine and distinct labels for generation, validation, simulation, and verification.
- Show selected/resolved strategy, effective settings, conformance, overrides, conflicts, simulation coverage, verdict, and assumptions.
- Keep export permission separate from build verification; warnings cannot be converted into a green status by acknowledgement.
- Exit only when each UI state matches the backend status and stale states clear on every relevant change.

### Gate F — Regression, performance, rollout

- Run backend unit/API tests, frontend type/build checks, and end-to-end workflows for `full`, `remaining`, `selection`, both granularities, locked steps, and manual edits.
- Benchmark per-strategy p50/p95 runtime and memory on small, medium, and large fixtures. Set search/check budgets so cancellation is responsive and no supported strategy is systematically starved.
- Compare hard failures, objective conformance, final order, repair size, simulation verdict, save/reload, playback, and export.
- Release opt-in first; retain existing default. Promote Auto candidates only after each passes its own conformance and common validity gates. Roll back a strategy by disabling its selector/API choice without invalidating older saved sequences.

