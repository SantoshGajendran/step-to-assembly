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
  role?: string | null;
  children: AssemblyNode[];
}

export interface BomLine {
  part_no: string;
  qty: number;
  step_name: string;
  node_type: 'subassembly' | 'part';
  volume_mm3: number;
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
  custom_dir?: [number, number, number] | null;
  explode_dist_ratio?: number | null;
  move_with_parent_id?: string | null;
  auto_remove_dir?: [number, number, number] | null;
  auto_explode_dist?: number | null;
}

export interface CameraState {
  position: [number, number, number];
  target: [number, number, number];
  up: [number, number, number];
  zoom: number;
}

export interface StepConfig {
  custom_notes: boolean;
  auto_title?: string | null;
  auto_notes?: string | null;
  explode_factor: number;
  auto_spacing: boolean;
  previous_parts_mode: 'grey' | 'transparent' | 'hidden';
  base_part_always_visible: boolean;
  new_parts_color: string;
  show_arrows: boolean;
  show_labels: boolean;
  label_style: 'pill' | 'callout' | 'minimal';
  show_edges: boolean;
  quadrant: 'iso_ne' | 'iso_nw' | 'iso_se' | 'iso_sw' | 'custom';
  camera_state?: CameraState | null;
  lock_camera: boolean;
  auto_fit_bounds: boolean;
  show_parts_table: boolean;
  show_notes: boolean;
  show_legend: boolean;
  show_title_block: boolean;
  stamp: 'none' | 'DRAFT' | 'PRELIMINARY';
  table_columns: string[];
  paper_size: 'A3' | 'A4';
  orientation: 'landscape' | 'portrait';
  view_zoom: number;
  sheet_numbering: 'sequence' | 'standalone';
}

export interface AssemblyStep {
  step_id?: string;
  step_number: number;
  title: string;
  notes: string;
  bom: BomLine[];
  parts: StepPart[];
  locked?: boolean;
  custom_title?: boolean;
  config?: StepConfig;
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

export interface SequencerSettings {
  min_holders: number;
  overlap_tolerance_mm: number;
  contact_tolerance_mm: number;
  base_band_ratio: number;
  side_overlap_ratio: number;
  thin_aspect_ratio: number;
  elongated_aspect_ratio: number;
  hardware_vol_ratio: number;
  perimeter_margin_ratio: number;
  min_steps: number;
  max_steps: number;
  candidate_directions: number;
}

export interface ProjectSettings {
  tolerance_mm: number;
  max_parts_per_step: number;
  units: string;
  page_size: 'A3' | 'A4';
  lock_camera: boolean;
  assembly_name_override?: string | null;
  company_name?: string | null;
  up_axis?: 'auto' | '+Y' | '+Z' | '-Y' | '-Z';
  language?: string;
  autosave_interval_sec?: number;
  trash_retention_days?: number;
  embed_step_default?: boolean;
  export_options?: Record<string, unknown>;
  sequencer?: SequencerSettings;
}

export interface ImportResult {
  file_hash: string;
  filename: string;
  assembly_name: string;
  units: string;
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
  result?: ImportResult | null;
  export_info?: {
    pdf_path?: string | null;
    extra_files?: string[];
    step_results?: Array<{
      step_id: string;
      title: string;
      status: 'ok' | 'error';
      file_path?: string;
      error?: string;
      cached?: boolean;
    }>;
    elapsed_ms?: number;
  } | null;
}
