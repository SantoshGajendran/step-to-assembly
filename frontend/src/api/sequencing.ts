import type {
  AssemblyStep,
  JobStatus,
  ProjectSettings,
  RunSpec,
  SequenceProvenance,
  UpAxisChoice,
} from '../types';
import { apiFetch, apiPostJson } from './client';

export function fetchBaseSuggestion(
  fileHash: string,
  signal?: AbortSignal,
): Promise<{
  unit_id: string | null;
  part_no?: string;
  step_name?: string;
  instance_path?: string;
  volume_mm3?: number;
}> {
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/base-suggestion`, { signal });
}

export function fetchAutoBaseline(
  fileHash: string,
  upAxis?: UpAxisChoice,
  signal?: AbortSignal,
): Promise<{ up_axis: UpAxisChoice; steps: AssemblyStep[] }> {
  const q = upAxis ? `?up_axis=${encodeURIComponent(upAxis)}` : '';
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/auto-baseline${q}`, { signal });
}

export function checkSinglePath(
  fileHash: string,
  payload: {
    unit_id: string;
    remove_dir: number[];
    obstacle_unit_ids: string[];
    settings?: ProjectSettings;
    allow_empty_obstacles?: boolean;
  },
  signal?: AbortSignal,
): Promise<{
  unit_id: string;
  collision_free: boolean;
  min_clearance_mm?: number;
  blocked_by?: string[];
}> {
  return apiPostJson(`/api/project/${encodeURIComponent(fileHash)}/check-path`, payload, { signal });
}

export function validateSequence(
  fileHash: string,
  payload: {
    steps: AssemblyStep[];
    settings?: ProjectSettings;
    run_spec?: RunSpec | null;
    is_manual_edit?: boolean;
  },
  signal?: AbortSignal,
): Promise<{
  steps: AssemblyStep[];
  support_warnings?: string[];
  interlock_warnings?: string[];
  diagnostics?: unknown[];
  unresolved_count?: number;
  provenance?: SequenceProvenance | null;
}> {
  return apiPostJson(`/api/project/${encodeURIComponent(fileHash)}/validate-sequence`, payload, { signal });
}

export function startAutoFixJob(
  fileHash: string,
  payload: {
    steps: AssemblyStep[];
    settings?: ProjectSettings;
    run_spec?: RunSpec | null;
    is_manual_edit?: boolean;
  },
  signal?: AbortSignal,
): Promise<JobStatus> {
  return apiPostJson<JobStatus>(`/api/project/${encodeURIComponent(fileHash)}/auto-fix-job`, payload, { signal });
}

export function fetchAutoFixResult(
  jobId: string,
  signal?: AbortSignal,
): Promise<{
  steps: AssemblyStep[];
  raw_warnings_count?: number;
  accepted_manual_count?: number;
  unresolved_count?: number;
  diagnostics?: unknown[];
  provenance?: SequenceProvenance | null;
}> {
  return apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/auto-fix-result`, { signal });
}

export function startAutoRecordJob(
  fileHash: string,
  payload: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<JobStatus> {
  return apiPostJson<JobStatus>(`/api/project/${encodeURIComponent(fileHash)}/auto-record`, payload, { signal });
}

export function fetchAutoRecordMeta(jobId: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  return apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/auto-record-meta`, { signal });
}
