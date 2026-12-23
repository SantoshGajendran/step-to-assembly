export interface PlaybackOverlays {
  arrows: boolean;
  labels: boolean;
  titleNote: boolean;
  counter: boolean;
  autoFrame: boolean;
}

export interface SimulationPathSegment {
  start_offset: number[];
  end_offset: number[];
  length_mm: number;
}

export interface SimulationPartReport {
  step_number: number;
  unit_id: string;
  part_no: string;
  verdict: 'green' | 'amber' | 'red';
  min_clearance_mm: number;
  retraction_mm: number;
  local_interference_mm: number;
  colliding_unit_ids: string[];
  colliding_part_nos: string[];
  samples_checked: number;
  explode_too_short: boolean;
  path_segments: SimulationPathSegment[];
  elapsed_ms: number;
  reason: string;
  supported?: boolean;
  support_note?: string;
  fastener_after_host_ok?: boolean;
  tool_access_ok?: boolean;
  tool_cone_blockers?: string[];
  tool_cone_segment?: SimulationPathSegment | null;
  endpoint_ok?: boolean;
  geometry_check_status?: 'checked' | 'missing' | 'corrupt' | 'empty' | 'exempt';
  confidence?: 'confirmed' | 'heuristic' | 'guessed';
  tool_access_checked?: boolean;
}

export interface SimulationStepReport {
  step_number: number;
  title: string;
  verdict: 'green' | 'amber' | 'red';
  parts: SimulationPartReport[];
  elapsed_ms: number;
  parts_held_count?: number;
  parts_held_note?: string;
  floating_unit_ids?: string[];
  fastener_host_issues?: string[];
  tool_access_issues?: string[];
  joint_transitions?: Array<Record<string, unknown>>;
  reorientation_deg?: number;
  cache_hit?: boolean;
}

export interface SimulationDisagreement {
  step_number: number;
  unit_id: string;
  part_no: string;
  simulator_verdict: 'green' | 'amber' | 'red';
  validator_collision_free?: boolean | null;
  kind: 'definition_difference' | 'defect';
  detail: string;
}

export interface SimulationBadge {
  status: 'passed' | 'passed_with_unchecked' | 'stale' | 'failed' | 'not_simulated';
  label: string;
  variant_id?: string | null;
  step_state_hash: string;
  saved_state_hash: string;
  simulator_version: string;
  verdict?: 'green' | 'amber' | 'red' | null;
  assumptions: string[];
  unchecked_items?: Array<{ unit_id: string; reason: string }>;
  timestamp?: string | null;
  sequence_complete?: boolean | null;
  physical_verification_complete?: boolean | null;
}

export interface SimulationReport {
  simulator_version: string;
  variant_id?: string | null;
  state_source: 'live_request' | 'saved_project';
  assumptions: string[];
  step_state_hash: string;
  fit_tolerance_mm: number;
  tolerance_mm: number;
  verdict: 'green' | 'amber' | 'red';
  steps: SimulationStepReport[];
  disagreements: SimulationDisagreement[];
  total_elapsed_s: number;
  pruning_ratio: number;
  peak_ram_mb: number | null;
  green_count: number;
  amber_count: number;
  red_count: number;
  completeness_ok?: boolean;
  sequence_complete?: boolean;
  physical_verification_complete?: boolean;
  duplicate_unit_ids?: string[];
  missing_unit_ids?: string[];
  endpoint_mismatch_unit_ids?: string[];
  geometry_exempt_unit_ids?: string[];
  tool_access_unchecked_unit_ids?: string[];
  unchecked_items?: Array<{ unit_id: string; reason: string }>;
  total_reorientations?: number;
  max_parts_held_estimate?: number;
  prefix_cache_hits?: number;
  timestamp?: string;
}
