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
}

export interface AssemblyStep {
  step_number: number;
  title: string;
  notes: string;
  bom: BomLine[];
  parts: StepPart[];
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

export interface ProjectSettings {
  tolerance_mm: number;
  max_parts_per_step: number;
  units: string;
  page_size: 'A3' | 'A4';
  lock_camera: boolean;
  assembly_name_override?: string | null;
  company_name?: string | null;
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
  status: 'queued' | 'parsing' | 'tessellating' | 'checking' | 'done' | 'error';
  progress: number;
  stage: string;
  error?: string | null;
  result?: ImportResult | null;
}
