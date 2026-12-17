export type UnitChoice = 'mm' | 'inch' | 'm';
export type UpAxisChoice = '+Y' | '+Z' | '-Y' | '-Z';
export type LineAxisChoice = '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z';

export interface BoundingBox {
  min: [number, number, number];
  max: [number, number, number];
}

export interface ExtractedMetadata {
  product_name?: string | null;
  description?: string | null;
  revision?: string | null;
  material?: string | null;
  density?: number | null;
  source?: string;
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
  extracted_metadata?: ExtractedMetadata | null;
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

export interface GeometryWarning {
  part_no: string;
  node_id?: string;
  mesh_id?: string | null;
  check_type: 'brep_validity' | 'solid_validity' | 'shell_closure' | 'edge_validity';
  severity: 'warning' | 'error';
  message: string;
}

export interface ModelChecks {
  duplicates: DuplicateWarning[];
  unnamed_parts: string[];
  zero_volume_parts: string[];
  no_contact_parts: string[];
  single_part_subassemblies: string[];
  geometry_warnings?: GeometryWarning[];
  transform_warnings?: string[];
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
