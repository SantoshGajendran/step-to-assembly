export type UnitChoice = 'mm' | 'inch' | 'm';
export type UpAxisChoice = '+Y' | '+Z' | '-Y' | '-Z';

export interface BoundingBox {
  min: [number, number, number];
  max: [number, number, number];
}

export interface AssemblyNode {
  id: string;
  instance_name: string;
  step_name: string;
  part_no: string;
  instance_path?: string;
  node_type: 'assembly' | 'subassembly' | 'part';
  transform: number[];
  color?: [number, number, number] | null;
  volume_mm3: number;
  bbox?: BoundingBox | null;
  mesh_id?: string | null;
  children: AssemblyNode[];
}

export interface BomLine {
  part_no: string;
  qty: number;
  step_name: string;
  node_type: 'subassembly' | 'part';
  volume_mm3: number;
  item_no?: number | null;
}

export interface DuplicateWarning {
  part_no: string;
  step_name: string;
  total_instances: number;
  duplicate_pairs: [string, string][];
  position_hint: string;
  message: string;
}

export interface ModelChecks {
  duplicates: DuplicateWarning[];
  unnamed_parts: string[];
  zero_volume_parts: string[];
  no_contact_parts: string[];
  single_part_subassemblies: string[];
}

export interface SubassemblyPart {
  node_id: string;
  part_no: string;
  step_name: string;
  is_base: boolean;
  volume_mm3: number;
  explode_dir: [number, number, number];
  explode_dist: number;
}

export interface SubassemblySpec {
  subassembly_id?: string;
  part_no: string;
  step_name: string;
  qty_per_top_level: number;
  instance_ids: string[];
  representative_id: string;
  base_part_id: string;
  base_part_no: string;
  base_part_volume_mm3: number;
  part_count: number;
  bom: BomLine[];
  parts: SubassemblyPart[];
  notes: string[];
}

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

export interface PartMeta {
  material?: string | null;
  finish?: string | null;
  vendor?: string | null;
  make_or_buy?: '' | 'make' | 'buy';
}

export interface CustomSubassemblyGroup {
  group_id: string;
  title: string;
  leaf_ids: string[];
}

export type ExportLanguage = 'en' | 'de' | 'fr' | 'es' | 'ta' | 'ja';

export type JointStateChoice = 'placed' | 'loose' | 'snug' | 'final';
export type StepOperationChoice = 'place' | 'fit_loose' | 'close' | 'fasten' | 'torque' | 'route' | 'inspect';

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

export interface RecordedSequence {
  steps: AssemblyStep[];
  base_unit_id?: string | null;
  base_instance_path?: string | null;
  updated_at?: string | null;
}

export interface SequenceMatchReport {
  matched_count: number;
  missing_parts: string[];
  new_parts: string[];
}

export interface SequenceConstraint {
  kind: 'before' | 'group' | 'last';
  a_part_or_unit?: string | null;
  b_part_or_unit?: string | null;
  unit_or_part_nos?: string[];
}

export type SequenceStrategyChoice =
  | 'auto'
  | 'outside_in'
  | 'exposure_peel'
  | 'bottom_up'
  | 'inside_out'
  | 'subassembly_first'
  | 'axial_stack'
  | 'line_sweep';

export type CategoryProfileChoice =
  | 'generic'
  | 'enclosure'
  | 'mechanical_frame'
  | 'electrical_panel';

export interface SequenceDiagnosticIssue {
  issue_id: string;
  severity: 'error' | 'warning' | 'info';
  kind: 'support' | 'interlock' | 'intra_step' | 'joint' | 'access' | 'process';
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

export interface ProjectSettings {
  tolerance_mm: number;
  max_parts_per_step: number;
  units: UnitChoice;
  up_axis: UpAxisChoice;
  up_axis_suggested?: UpAxisChoice | null;
  page_size: 'A3' | 'A4';
  lock_camera: boolean;
  assembly_name_override?: string | null;
  company_name?: string | null;
  doc_number?: string | null;
  revision?: string | null;
  logo_data_uri?: string | null;
  monochrome_print?: boolean;
  export_language?: ExportLanguage;
  include_subassemblies: boolean;
  included_subassembly_ids?: string[] | null;
  suppressed_leaf_ids?: string[];
  ignored_qa_keys?: string[];
  part_metadata?: Record<string, PartMeta>;
  subassembly_cameras?: Record<string, StepCamera>;
  custom_subassembly_groups?: CustomSubassemblyGroup[];
  flattened_subassembly_ids?: string[];
  group_identical_fasteners?: boolean;
  sequence_constraints?: SequenceConstraint[];
  item_numbers?: Record<string, number>;
  part_no_overrides?: Record<string, string>;
  sequence_strategy?: SequenceStrategyChoice;
  category_profile?: CategoryProfileChoice;
  fastener_order?: 'after_host' | 'batch_end';
  line_axis?: '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z' | null;
  exposure_band_margin?: number;
  role_overrides?: Record<string, 'base' | 'upright' | 'deck' | 'inner' | 'panel' | 'door'>;
  reference_sequence?: Array<{ instance_path?: string | null; part_no?: string | null; step_number: number }>;
  joints?: JointSpec[];
  learned_rules?: SequenceConstraint[];
  solver_rule_version?: number;
}

export interface ImportResult {
  parser_version?: number;
  file_hash: string;
  filename: string;
  assembly_name: string;
  raw_assembly_name?: string | null;
  units: UnitChoice;
  total_instances: number;
  unique_parts: number;
  subassembly_count: number;
  tree: AssemblyNode;
  top_level_bom: BomLine[];
  flat_bom: BomLine[];
  subassemblies: SubassemblySpec[];
  steps: AssemblyStep[];
  recorded_sequence?: RecordedSequence | null;
  sequence_match_report?: SequenceMatchReport | null;
  settings: ProjectSettings;
  project_file_path?: string | null;
  checks: ModelChecks;
  glb_files: Record<string, string>;
}

export interface JobStatus {
  job_id: string;
  status: 'queued' | 'parsing' | 'tessellating' | 'checking' | 'done' | 'error' | 'cancelled';
  progress: number;
  stage: string;
  error?: string | null;
  output_path?: string | null;
  result?: ImportResult | null;
}

export interface HealthInfo {
  status: string;
  default_output_dir?: string;
  capabilities?: {
    pdf_2d: boolean;
    pdf_3d: boolean;
    xlsx: boolean;
    chromium: boolean;
    decimation: boolean;
  };
  missing_deps?: string[];
  remediation_hints?: string[];
}

export interface ProjectSummary {
  file_hash: string;
  filename: string;
  assembly_name: string;
  total_instances: number;
  unique_parts: number;
  subassembly_count: number;
  step_count: number;
  recorded_step_count: number;
  has_saved_project: boolean;
  has_draft: boolean;
  updated_at: string;
  thumb_url?: string | null;
}

export interface ProjectDraft {
  draft_schema_version: number;
  file_hash: string;
  saved_at: string;
  base_project_updated_at?: string | null;
  sequence_source: 'automatic' | 'recorded';
  steps: AssemblyStep[];
  recorded_steps: AssemblyStep[];
  settings: ProjectSettings;
  undo_stack: Array<Record<string, unknown>>;
  redo_stack: Array<Record<string, unknown>>;
}

export interface ExportReadinessReport {
  sequence_source: 'automatic' | 'recorded';
  active_leaf_count: number;
  sequenced_leaf_count: number;
  suppressed_leaf_count: number;
  unsequenced_leaf_ids: string[];
  unsequenced_part_nos: string[];
  collision_warning_steps: Array<{ step_number: number; title: string; parts: string[] }>;
  unchecked_steps: Array<{ step_number: number; title: string; parts: string[] }>;
  blank_title_steps: Array<{ step_number: number; title: string }>;
  blockers?: string[];
  can_export?: boolean;
  ready: boolean;
}
