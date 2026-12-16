import type { HealthInfo, JobStatus } from '../types';

export class ApiError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly context?: Record<string, unknown>;

  constructor(
    message: string,
    status: number,
    errorCode = `HTTP_${status}`,
    context?: Record<string, unknown>,
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.errorCode = errorCode;
    this.context = context;
  }
}

export function isAbortError(err: unknown): boolean {
  return (
    err instanceof DOMException && err.name === 'AbortError'
  ) || (err instanceof Error && err.name === 'AbortError');
}

export async function parseErrorResponse(res: Response, fallbackMessage?: string): Promise<ApiError> {
  let detail = fallbackMessage || `Request failed (${res.status})`;
  let errorCode = `HTTP_${res.status}`;
  let context: Record<string, unknown> | undefined;
  try {
    const text = await res.text();
    if (text) {
      const parsed = JSON.parse(text) as {
        error_code?: string;
        detail?: unknown;
        context?: Record<string, unknown>;
      };
      if (parsed && typeof parsed === 'object') {
        if (parsed.error_code) errorCode = parsed.error_code;
        if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
          detail = parsed.detail;
        } else if (parsed.detail != null) {
          detail = JSON.stringify(parsed.detail);
        }
        if (parsed.context && typeof parsed.context === 'object') {
          context = parsed.context;
        }
      } else {
        detail = text;
      }
    }
  } catch {
    // Non-JSON error body; keep fallback detail
  }
  return new ApiError(detail, res.status, errorCode, context);
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export function apiPostJson<T>(
  path: string,
  body: unknown,
  opts?: { method?: 'POST' | 'PUT' | 'PATCH'; signal?: AbortSignal },
): Promise<T> {
  return apiFetch<T>(path, {
    method: opts?.method ?? 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: opts?.signal,
  });
}

export interface PollJobOptions {
  intervalMs?: number;
  signal?: AbortSignal;
  onProgress?: (job: JobStatus) => void | Promise<void>;
}

export function waitMs(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * Poll `/api/jobs/{jobId}` until `done`, `error`, or `cancelled`.
 * Throws ApiError on HTTP failure, Job terminal error, or 'JobCancelled' / AbortError.
 */
export async function pollJob(jobId: string, opts?: PollJobOptions): Promise<JobStatus> {
  const intervalMs = opts?.intervalMs ?? 450;
  while (true) {
    if (opts?.signal?.aborted) {
      throw new DOMException('Aborted', 'AbortError');
    }
    const job = await apiFetch<JobStatus>(`/api/jobs/${encodeURIComponent(jobId)}`, {
      signal: opts?.signal,
    });
    if (opts?.onProgress) {
      await opts.onProgress(job);
    }
    if (job.status === 'done') {
      return job;
    }
    if (job.status === 'cancelled') {
      const cancelErr = new ApiError(job.error || 'Job cancelled', 499, 'JOB_CANCELLED');
      cancelErr.name = 'JobCancelled';
      throw cancelErr;
    }
    if (job.status === 'error') {
      throw new ApiError(job.error || job.stage || 'Job failed', 500, 'JOB_FAILED');
    }
    await waitMs(intervalMs, opts?.signal);
  }
}

export async function cancelJob(jobId: string): Promise<void> {
  await fetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }).catch(() => undefined);
}

export async function stopJobUseBest(jobId: string): Promise<void> {
  await fetch(`/api/jobs/${encodeURIComponent(jobId)}/stop-use-best`, { method: 'POST' }).catch(() => undefined);
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthInfo> {
  return apiFetch<HealthInfo>('/api/health', { signal });
}
