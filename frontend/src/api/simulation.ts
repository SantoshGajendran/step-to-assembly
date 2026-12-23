import type { AssemblyStep, JobStatus, ProjectSettings, SimulationBadge, SimulationReport } from '../types';
import { apiFetch, apiPostJson } from './client';

export function startSimulateJob(
  fileHash: string,
  payload: {
    steps?: AssemblyStep[];
    settings?: ProjectSettings;
    use_saved?: boolean;
    sequence_source?: 'automatic' | 'recorded';
    variant_id?: string | null;
  },
  signal?: AbortSignal,
): Promise<JobStatus> {
  return apiPostJson<JobStatus>(`/api/project/${encodeURIComponent(fileHash)}/simulate-job`, payload, { signal });
}

export function fetchSimulateJobReport(jobId: string, signal?: AbortSignal): Promise<SimulationReport> {
  return apiFetch<SimulationReport>(`/api/jobs/${encodeURIComponent(jobId)}/simulate-report`, { signal });
}

export function fetchSimulationBadge(
  fileHash: string,
  variantId?: string | null,
  signal?: AbortSignal,
  sequenceSource?: 'automatic' | 'recorded',
): Promise<SimulationBadge> {
  const params = new URLSearchParams();
  if (variantId) params.set('variant_id', variantId);
  if (sequenceSource) params.set('sequence_source', sequenceSource);
  const q = params.toString() ? `?${params.toString()}` : '';
  return apiFetch<SimulationBadge>(`/api/project/${encodeURIComponent(fileHash)}/simulation-badge${q}`, { signal });
}

export function fetchSavedSimulationReport(
  fileHash: string,
  variantId?: string | null,
  signal?: AbortSignal,
): Promise<SimulationReport> {
  const q = variantId ? `?variant_id=${encodeURIComponent(variantId)}` : '';
  return apiFetch<SimulationReport>(`/api/project/${encodeURIComponent(fileHash)}/simulation-report${q}`, { signal });
}
