import type {
  BuildVariant,
  CustomSubassemblyGroup,
  ImportResult,
  JobStatus,
  ProjectDraft,
  ProjectSettings,
  ProjectSummary,
  SimulationBadge,
  UpAxisChoice,
  VariantCompareResponse,
} from '../types';
import { apiFetch, apiPostJson } from './client';

export function listProjects(signal?: AbortSignal): Promise<ProjectSummary[]> {
  return apiFetch<ProjectSummary[]>('/api/projects', { signal });
}

export function openProject(fileHash: string, signal?: AbortSignal): Promise<ImportResult> {
  return apiFetch<ImportResult>(`/api/projects/${encodeURIComponent(fileHash)}/open`, {
    method: 'POST',
    signal,
  });
}

export function deleteProject(fileHash: string, permanent = false): Promise<{ deleted: boolean; trashed: boolean; file_hash: string }> {
  const q = permanent ? '?permanent=true' : '';
  return apiFetch(`/api/projects/${encodeURIComponent(fileHash)}${q}`, { method: 'DELETE' });
}

export function restoreProject(fileHash: string): Promise<{ restored: boolean; file_hash: string }> {
  return apiFetch(`/api/projects/${encodeURIComponent(fileHash)}/restore`, { method: 'POST' });
}

export function importSampleStep(filename?: string): Promise<JobStatus> {
  const q = filename ? `?filename=${encodeURIComponent(filename)}` : '';
  return apiFetch<JobStatus>(`/api/import-sample${q}`, { method: 'POST' });
}

export function uploadCadOrBundle(file: File): Promise<JobStatus> {
  const ext = file.name.split('.').pop()?.toLowerCase() ?? '';
  const endpoint = ext === 'stepasm' ? '/api/project/import-bundle' : '/api/upload';
  const form = new FormData();
  form.append('file', file);
  return apiFetch<JobStatus>(endpoint, { method: 'POST', body: form });
}

export function saveProjectThumbnail(fileHash: string, dataUrl: string): Promise<{ saved: boolean; thumb_url: string }> {
  return apiPostJson(`/api/projects/${encodeURIComponent(fileHash)}/thumb`, { data_url: dataUrl });
}

export function fetchProjectDraft(fileHash: string, signal?: AbortSignal): Promise<{
  draft: ProjectDraft | null;
  backup_draft: ProjectDraft | null;
  saved_updated_at?: string | null;
  saved_is_newer: boolean;
}> {
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/draft`, { signal });
}

export function saveProjectDraft(fileHash: string, draft: ProjectDraft): Promise<{ saved: boolean; saved_at: string }> {
  return apiPostJson(`/api/project/${encodeURIComponent(fileHash)}/draft`, draft, { method: 'PUT' });
}

export function deleteProjectDraft(fileHash: string, purgeBackups = false): Promise<void> {
  const q = purgeBackups ? '?purge_backups=true' : '';
  return apiFetch<void>(`/api/project/${encodeURIComponent(fileHash)}/draft${q}`, { method: 'DELETE' }).catch(() => undefined);
}

export function saveProject(fileHash: string, payload: Record<string, unknown>, signal?: AbortSignal): Promise<ImportResult> {
  return apiPostJson<ImportResult>(`/api/project/${encodeURIComponent(fileHash)}`, payload, {
    method: 'PUT',
    signal,
  });
}

export function resetProject(fileHash: string, signal?: AbortSignal): Promise<ImportResult> {
  return apiFetch<ImportResult>(`/api/project/${encodeURIComponent(fileHash)}/reset`, { method: 'POST', signal });
}

export function orientProjectPreview(
  fileHash: string,
  payload: {
    prev_up_axis: UpAxisChoice;
    next_up_axis: UpAxisChoice;
    steps: unknown[];
    recorded_sequence?: unknown;
    settings?: ProjectSettings;
  },
  signal?: AbortSignal,
): Promise<ImportResult> {
  return apiPostJson<ImportResult>(`/api/project/${encodeURIComponent(fileHash)}/orient`, payload, { signal });
}

export function recomputeDirections(fileHash: string, signal?: AbortSignal): Promise<ImportResult> {
  return apiFetch<ImportResult>(`/api/project/${encodeURIComponent(fileHash)}/recompute-directions`, {
    method: 'POST',
    signal,
  });
}

export function validateLogoUpload(fileHash: string, dataUrl: string): Promise<{ logo_data_uri: string | null }> {
  return apiPostJson(`/api/project/${encodeURIComponent(fileHash)}/logo`, { data_url: dataUrl });
}

export function fetchHardwareClusters(fileHash: string, signal?: AbortSignal): Promise<{ clusters: Array<Record<string, unknown>> }> {
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/hardware-clusters`, { signal });
}

export function updateSubassemblyStructure(
  fileHash: string,
  payload: {
    custom_groups: CustomSubassemblyGroup[];
    flattened_subassembly_ids: string[];
  },
): Promise<ImportResult> {
  return apiPostJson<ImportResult>(`/api/project/${encodeURIComponent(fileHash)}/subassembly-structure`, payload);
}

export function listBuildVariants(
  fileHash: string,
  signal?: AbortSignal,
): Promise<{
  build_variants: BuildVariant[];
  active_variant_id?: string | null;
  badges?: Record<string, SimulationBadge>;
}> {
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/variants`, { signal });
}

export function createBuildVariant(
  fileHash: string,
  payload: Record<string, unknown>,
): Promise<{ variant: BuildVariant; result: ImportResult }> {
  return apiPostJson(`/api/project/${encodeURIComponent(fileHash)}/variants`, payload);
}

export function updateBuildVariant(
  fileHash: string,
  variantId: string,
  payload: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<{ variant: BuildVariant; result: ImportResult }> {
  return apiPostJson(`/api/project/${encodeURIComponent(fileHash)}/variants/${encodeURIComponent(variantId)}`, payload, {
    method: 'PATCH',
    signal,
  });
}

export function deleteBuildVariant(
  fileHash: string,
  variantId: string,
): Promise<{ deleted: string; result: ImportResult }> {
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/variants/${encodeURIComponent(variantId)}`, {
    method: 'DELETE',
  });
}

export function compareBuildVariants(
  fileHash: string,
  variantAId: string,
  variantBId: string,
  signal?: AbortSignal,
): Promise<VariantCompareResponse> {
  return apiFetch<VariantCompareResponse>(
    `/api/project/${encodeURIComponent(fileHash)}/variants/compare?a=${encodeURIComponent(variantAId)}&b=${encodeURIComponent(variantBId)}`,
    { signal },
  );
}

export function previewRevisionDiff(
  targetHash: string,
  sourceHash: string,
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  return apiPostJson(`/api/project/${encodeURIComponent(targetHash)}/revision-diff`, { source_hash: sourceHash }, { signal });
}

export function carryoverRevision(
  targetHash: string,
  payload: { source_hash: string; create_variant: boolean; variant_name?: string },
): Promise<{ result: ImportResult; report: unknown; affected_steps: number[] }> {
  return apiPostJson(`/api/project/${encodeURIComponent(targetHash)}/revision-carryover`, payload);
}

export function previewBomImportFile(
  fileHash: string,
  file: File,
  signal?: AbortSignal,
): Promise<{
  matched: Array<{ csv_part_no: string; matched_part_no: string; role: string | null; meta: Record<string, string> }>;
  unmatched: Array<{ part_no: string; role: string | null; reason: string }>;
  proposed_role_overrides: Record<string, string>;
  proposed_part_metadata: Record<string, Record<string, string>>;
}> {
  const fd = new FormData();
  fd.append('file', file);
  return apiFetch(`/api/project/${encodeURIComponent(fileHash)}/bom-import-preview-file`, {
    method: 'POST',
    body: fd,
    signal,
  });
}
