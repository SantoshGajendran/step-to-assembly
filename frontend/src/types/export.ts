import type { ImportResult } from './project';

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

export interface ExportReadinessReport {
  sequence_source: 'automatic' | 'recorded';
  active_leaf_count: number;
  sequenced_leaf_count: number;
  suppressed_leaf_count: number;
  unsequenced_leaf_ids: string[];
  unsequenced_part_nos: string[];
  collision_warning_steps: Array<{ step_number: number; title: string; parts: string[] }>;
  unchecked_steps: Array<{ step_number: number; title: string; parts: string[] }>;
  duplicate_leaf_ids: string[];
  unresolved_unit_ids: string[];
  blank_title_steps: Array<{ step_number: number; title: string }>;
  unchecked_items?: Array<{ unit_id: string; part_no: string; reason: string; step_number: number }>;
  blockers?: string[];
  can_export?: boolean;
  ready: boolean;
}
