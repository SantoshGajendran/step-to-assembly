import type { AssemblyNode, BomLine, LineAxisChoice, ModelChecks, SubassemblySpec, UnitChoice, UpAxisChoice } from './cad';
import type {
  AssemblyStep,
  CategoryProfileChoice,
  JointSpec,
  MountingTree,
  RecordedSequence,
  SequenceConstraint,
  SequenceMatchReport,
  SequenceProvenance,
  SequenceStrategyChoice,
  StepCamera,
  StrategyScore,
} from './sequencing';
import type { SimulationBadge } from './simulation';

export type ExportLanguage = 'en' | 'de' | 'fr' | 'es' | 'ta' | 'ja';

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
  geometry_exemptions?: Record<string, string>;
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
  role_overrides?: Record<string, 'base' | 'upright' | 'deck' | 'inner' | 'panel' | 'door' | 'fastener'>;
  part_type_overrides?: Record<string, string>;
  min_parts_per_step?: number;
  use_mate_axes?: boolean;
  deterministic_auto_race?: boolean;
  anchor_unit_id?: string | null;
  anchor_instance_path?: string | null;
  anchor_part_no?: string | null;
  build_axis?: [number, number, number] | null;
  fit_tolerance_mm?: number;
  reference_sequence?: Array<{ instance_path?: string | null; part_no?: string | null; step_number: number }>;
  joints?: JointSpec[];
  learned_rules?: SequenceConstraint[];
  solver_rule_version?: number;
}

export interface BuildVariant {
  variant_id: string;
  name: string;
  description?: string;
  is_baseline?: boolean;
  steps: AssemblyStep[];
  raw_steps?: AssemblyStep[];
  provenance?: SequenceProvenance | null;
  sequence_strategy?: SequenceStrategyChoice;
  category_profile?: CategoryProfileChoice;
  fastener_order?: 'after_host' | 'batch_end';
  line_axis?: LineAxisChoice | null;
  exposure_band_margin?: number;
  role_overrides?: Record<string, 'base' | 'upright' | 'deck' | 'inner' | 'panel' | 'door' | 'fastener'> | null;
  sequence_constraints?: SequenceConstraint[] | null;
  included_subassembly_ids?: string[] | null;
  include_subassemblies?: boolean;
  strategy_alternatives?: StrategyScore[];
  created_at?: string;
  updated_at?: string;
}

export interface VariantCompareMeta {
  variant_id: string;
  name: string;
  is_baseline: boolean;
  strategy_used: string;
  strategy_conformance: string;
  step_count: number;
  covered_leaves: number;
  unresolved_count: number;
  sim_badge: SimulationBadge;
}

export interface VariantCompareResponse {
  variant_a: VariantCompareMeta;
  variant_b: VariantCompareMeta;
  kendall_tau_distance: number;
  kendall_tau_pairs: number;
  kendall_tau_normalized: number;
  step_count_delta: number;
  moved_parts: Array<{
    unit_id: string;
    part_no: string;
    from_step: number | null;
    to_step: number | null;
  }>;
  direction_diffs: Array<{
    unit_id: string;
    part_no: string;
    dir_a: number[];
    dir_b: number[];
  }>;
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
  build_variants?: BuildVariant[];
  active_variant_id?: string | null;
  settings: ProjectSettings;
  project_file_path?: string | null;
  checks: ModelChecks;
  mounting_tree?: MountingTree | null;
  glb_files: Record<string, string>;
  state_hash?: string;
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
  build_variants?: BuildVariant[];
  active_variant_id?: string | null;
  settings: ProjectSettings;
  undo_stack: Array<Record<string, unknown>>;
  redo_stack: Array<Record<string, unknown>>;
}
