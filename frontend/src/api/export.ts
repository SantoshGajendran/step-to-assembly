import type {
  AssemblyStep,
  ExportReadinessReport,
  JobStatus,
  ProjectSettings,
  RecordedSequence,
} from '../types';
import { apiFetch, apiPostJson } from './client';

export function postExportReadiness(
  fileHash: string,
  payload: {
    sequence_source: 'automatic' | 'recorded';
    variant_id?: string | null;
    steps?: AssemblyStep[];
  },
  signal?: AbortSignal,
): Promise<ExportReadinessReport> {
  return apiPostJson<ExportReadinessReport>(`/api/export/${encodeURIComponent(fileHash)}/readiness`, payload, { signal });
}

export function fetch3dEstimate(
  fileHash: string,
  quality: 'low' | 'medium' | 'high',
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  return apiFetch(`/api/export/${encodeURIComponent(fileHash)}/3d-estimate?quality=${encodeURIComponent(quality)}`, { signal });
}

export function postSheetPlan(
  fileHash: string,
  payload: {
    sequence_source: 'automatic' | 'recorded';
    variant_id?: string | null;
    include_subassemblies?: boolean;
    included_subassembly_ids?: string[] | null;
    steps?: AssemblyStep[];
    recorded_sequence?: RecordedSequence | null;
    clear_recorded_sequence?: boolean;
    settings?: ProjectSettings;
  },
  signal?: AbortSignal,
): Promise<{ total_sheets: number; counts: Record<string, number>; summary_text: string }> {
  return apiPostJson(`/api/export/${encodeURIComponent(fileHash)}/sheet-plan`, payload, { signal });
}

export function postSheetSpec(
  fileHash: string,
  payload: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<{ spec: Record<string, unknown> | null; total_sheets: number }> {
  return apiPostJson(`/api/export/${encodeURIComponent(fileHash)}/sheet-spec`, payload, { signal });
}

export function startPdfExportJob(
  fileHash: string,
  payload: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<JobStatus> {
  return apiPostJson<JobStatus>(`/api/export/${encodeURIComponent(fileHash)}/pdf-job`, payload, { signal });
}

export function startPdf3dExportJob(
  fileHash: string,
  payload: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<JobStatus> {
  return apiPostJson<JobStatus>(`/api/export/${encodeURIComponent(fileHash)}/pdf3d-job`, payload, { signal });
}

export function openExportPath(path: string, revealFolder = true): Promise<{ opened: string }> {
  return apiPostJson('/api/open-path', { path, reveal_folder: revealFolder });
}
