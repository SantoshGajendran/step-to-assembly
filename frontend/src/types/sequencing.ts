import type { BomLine, LineAxisChoice } from './cad';

export type SelectionLevel = 'part' | 'subassembly' | 'identical';
export type AutoRecordGranularity = 'units' | 'leaves';

export type JointStateChoice = 'placed' | 'loose' | 'snug' | 'final';
export type StepOperationChoice = 'place' | 'fit_loose' | 'close' | 'fasten' | 'torque' | 'route' | 'inspect';

export type SequenceStrategyChoice =
  | 'auto'
  | 'beam'
  | 'outside_in'
  | 'exposure_peel'
  | 'bottom_up'
  | 'inside_out'
  | 'subassembly_first'
  | 'axial_stack'
  | 'line_sweep'
  | 'mounting_tree_dfs'
  | 'mounting_tree_bfs';

export type CategoryProfileChoice =
  | 'generic'
  | 'enclosure'
  | 'mechanical_frame'
  | 'electrical_panel';

export interface StepPart {
  unit_id: string;
  leaf_ids: string[];
  part_no: string;
  step_name: string;
  instance_path?: string;
  node_type: 'assembly' | 'subassembly' | 'part';
  center: [number, number, number];
  remove_dir: [number, number, number];
  explode_dist: number;
  collision_checked: boolean;
  collision_free: boolean;
  suggested?: boolean;
  role?: string | null;
  confidence?: number | null;
  explode_override?: boolean;
  item_no?: number | null;
  manual_insertion?: boolean;
  manual_reason?: string | null;
  manual_fingerprint?: string | null;
  collision_free_with_loose_fit?: boolean | null;
  requires_loose_fit?: boolean;
}

export interface StepCamera {
  position: [number, number, number];
  target: [number, number, number];
  zoom?: number;
}

export interface JointSpec {
  joint_id: string;
  kind: 'bolt' | 'clip' | 'weld' | 'press' | 'friction' | 'heuristic';
  fastener_unit_id: string;
  part_no: string;
  host_unit_id: string;
  host_part_no: string;
  mate_unit_ids?: string[];
  count: number;
  tool_access_dir?: number[] | null;
  confirmed: boolean;
  group_key: string;
}

export interface AssemblyStep {
  step_number: number;
  title: string;
  notes: string;
  bom: BomLine[];
  parts: StepPart[];
  source?: 'auto' | 'manual';
  locked?: boolean;
  operation?: StepOperationChoice;
  sub_operations?: string[];
  station?: string | null;
  joint_state?: JointStateChoice | null;
  joint_ids?: string[];
  gate_check?: string | null;
  reason?: string | null;
  requires_loose_fit?: boolean;
  working_part_order?: string[];
  tools_required?: string[];
  torque_spec?: string | null;
  safety_warning?: string | null;
  estimated_minutes?: number | null;
  camera?: StepCamera | null;
}

export interface PrecedenceEdge {
  before_unit_id: string;
  after_unit_id: string;
  reason: 'support' | 'fastener' | 'tool_cone' | 'geometry' | 'user' | 'collision';
  confirmed: boolean;
  edge_kind?: 'tree' | 'cross_edge';
}

export interface PrecedenceDAG {
  nodes: string[];
  edges: PrecedenceEdge[];
  acyclic: boolean;
  linearized_order?: string[];
}

export interface MountingTreeNode {
  unit_id: string;
  parent_unit_id?: string | null;
  parent_reason: 'joint' | 'support' | 'contact' | 'fallback';
  confidence: number;
  unsupported: boolean;
  child_unit_ids: string[];
}

export interface MountingTree {
  root_unit_id: string;
  nodes: MountingTreeNode[];
  cross_edges: PrecedenceEdge[];
  warnings: string[];
  state_hash: string;
}

export interface RunSpec {
  request_id: string;
  requested_strategy: SequenceStrategyChoice;
  resolved_strategy?: SequenceStrategyChoice | null;
  algorithm_version: string;
  objective_metric_version: string;
  profile: CategoryProfileChoice;
  fastener_order: 'after_host' | 'batch_end';
  granularity: 'units' | 'leaves';
  mode: 'full' | 'remaining' | 'selection';
  effective_anchor_unit_id?: string | null;
  effective_anchor_instance_path?: string | null;
  line_axis?: LineAxisChoice | null;
  exposure_band_margin: number;
  input_state_hash: string;
}

export interface SequenceProvenance {
  run_spec?: RunSpec | null;
  raw_sequence_fingerprint: string;
  final_sequence_fingerprint: string;
  strategy_conformance:
    | 'honored'
    | 'repaired_not_honored'
    | 'modified'
    | 'conflict'
    | 'legacy_unknown';
  physical_status: 'clean' | 'unresolved';
  repair_diff: Array<Record<string, unknown>>;
  generation_state:
    | 'not_generated'
    | 'generated'
    | 'repairing'
    | 'validating'
    | 'valid'
    | 'needs_review'
    | 'invalid'
    | 'simulating'
    | 'simulated';
}

export interface RecordedSequence {
  steps: AssemblyStep[];
  base_unit_id?: string | null;
  base_instance_path?: string | null;
  updated_at?: string | null;
  raw_steps?: AssemblyStep[];
  raw_steps_ref?: string | null;
  provenance?: SequenceProvenance | null;
}

export interface SequenceMatchReport {
  matched_count: number;
  missing_parts: string[];
  new_parts: string[];
  auto_applied_ids?: string[];
  review_queue_ids?: string[];
}

export interface SequenceConstraint {
  kind: 'before' | 'group' | 'last';
  a_part_or_unit?: string | null;
  b_part_or_unit?: string | null;
  unit_or_part_nos?: string[];
}

export interface SequenceDiagnosticIssue {
  issue_id: string;
  severity: 'error' | 'warning' | 'info';
  kind: 'support' | 'interlock' | 'intra_step' | 'joint' | 'access' | 'process' | 'coverage';
  confidence?: 'confirmed' | 'heuristic' | 'guessed';
  step_number: number;
  unit_id: string;
  part_no: string;
  blocked_by: string[];
  blocked_by_ids?: string[];
  knock_on_count: number;
  instance_count: number;
  message: string;
  suggestion: string;
  can_accept_manual: boolean;
  manual_reason?: string | null;
}

export interface StrategyScore {
  id: Exclude<SequenceStrategyChoice, 'auto'>;
  label: string;
  status?: 'completed' | 'timed_out' | 'failed' | 'skipped' | 'cancelled';
  termination_reason?: string;
  elapsed_ms?: number;
  hard_valid?: boolean;
  warnings: number;
  unresolved_errors?: number;
  unresolved_warnings?: number;
  support_warnings: number;
  interlock_warnings: number;
  steps: number;
  effort_score?: number;
  fixture_flips?: number;
  loose_rehandling?: number;
}
