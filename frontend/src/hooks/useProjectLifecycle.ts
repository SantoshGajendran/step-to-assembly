import { useCallback, useEffect, useState } from 'react';
import type { ProjectDraft, ProjectSummary } from '../types';

export interface ErrorTelemetry {
  error_code: string;
  detail: string;
  context?: Record<string, unknown>;
  timestamp: string;
}

export interface TrashToastState {
  fileHash: string;
  assemblyName: string;
  filename: string;
}

export function useProjectLifecycle() {
  const [recentProjects, setRecentProjects] = useState<ProjectSummary[]>([]);
  const [dirty, setDirty] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [lastErrorTelemetry, setLastErrorTelemetry] = useState<ErrorTelemetry | null>(null);
  const [trashToast, setTrashToast] = useState<TrashToastState | null>(null);
  const [pendingDraft, setPendingDraft] = useState<{
    draft: ProjectDraft;
    savedUpdatedAt: string | null;
    savedIsNewer?: boolean;
    isBackup?: boolean;
  } | null>(null);

  useEffect(() => {
    if (!saveMsg) return;
    const t = setTimeout(() => setSaveMsg(null), 3500);
    return () => clearTimeout(t);
  }, [saveMsg]);

  useEffect(() => {
    if (!trashToast) return;
    const t = setTimeout(() => setTrashToast(null), 10000);
    return () => clearTimeout(t);
  }, [trashToast]);

  const refreshRecentProjects = useCallback(() => {
    fetch('/api/projects')
      .then((r) => {
        if (!r.ok) throw new Error(`Could not load projects (HTTP ${r.status}).`);
        return r.json();
      })
      .then((rows) => {
        if (Array.isArray(rows)) setRecentProjects(rows);
      })
      .catch((err) => {
        console.warn('Failed to refresh projects:', err);
        setImportError(err instanceof Error ? err.message : 'Could not load recent projects.');
      });
  }, []);

  const setApiError = useCallback((fallbackMsg: string, payload?: unknown) => {
    const obj = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {};
    const detail = typeof obj.detail === 'string' && obj.detail ? obj.detail : fallbackMsg;
    const error_code = typeof obj.error_code === 'string' && obj.error_code ? obj.error_code : 'CLIENT_ERROR';
    const context =
      obj.context && typeof obj.context === 'object' ? (obj.context as Record<string, unknown>) : undefined;
    setImportError(detail);
    setLastErrorTelemetry({
      error_code,
      detail,
      context,
      timestamp: new Date().toISOString(),
    });
  }, []);

  return {
    recentProjects,
    setRecentProjects,
    dirty,
    setDirty,
    saveMsg,
    setSaveMsg,
    importError,
    setImportError,
    lastErrorTelemetry,
    setLastErrorTelemetry,
    trashToast,
    setTrashToast,
    pendingDraft,
    setPendingDraft,
    refreshRecentProjects,
    setApiError,
  };
}
