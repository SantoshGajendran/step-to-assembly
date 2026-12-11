import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Box,
  CheckCircle2,
  ExternalLink,
  FileDown,
  FolderOpen,
  Globe,
  Image,
  Layers,
  X,
} from 'lucide-react';
import type { AssemblyStep, BuildVariant, ExportReadinessReport, ImportResult, JobStatus, ProjectSettings } from '../types';
import { saveUserPreferences } from '../utils/preferences';

declare global {
  interface Window {
    electronAPI?: {
      selectFolder: () => Promise<string | null>;
    };
  }
}

interface Estimate3D {
  quality: 'low' | 'medium' | 'high';
  unique_triangles: number;
  instanced_triangles: number;
  estimated_size_mb: number;
  warning?: string | null;
}

interface SheetPlanPreview {
  total_sheets: number;
  counts: Record<string, number>;
  summary_text: string;
}

export const ExportPdfModal: React.FC<{
  result: ImportResult;
  initialMode?: 'static' | '3d';
  activeStep: AssemblyStep | null;
  activeSequenceSource: 'automatic' | 'recorded';
  recordedSteps?: AssemblyStep[];
  buildVariants?: BuildVariant[];
  activeVariantId?: string | null;
  dirty: boolean;
  onUpdateSettings: (patch: Partial<ProjectSettings>) => void;
  onBeforeExport: () => Promise<boolean | string>;
  onCapturePng?: () => string | null;
  onJumpToStep?: (stepNumber: number, partNo?: string) => void;
  onJobChange?: (job: JobStatus | null) => void;
  onReadinessLoadingChange?: (loading: boolean) => void;
  onClose: () => void;
}> = ({
  result,
  initialMode = 'static',
  activeStep,
  activeSequenceSource,
  recordedSteps,
  buildVariants,
  activeVariantId,
  dirty,
  onUpdateSettings,
  onBeforeExport,
  onCapturePng,
  onJumpToStep,
  onJobChange,
  onReadinessLoadingChange,
  onClose,
}) => {
  const [mode, setMode] = useState<'static' | '3d'>(initialMode);
  const [outputDir, setOutputDir] = useState('output');
  const [exportJob, setExportJob] = useState<JobStatus | null>(null);
  const [exportedPath, setExportedPath] = useState<string | null>(null);

  const variantsList = buildVariants && buildVariants.length > 0 ? buildVariants : result.build_variants ?? [];
  const defaultVariantId =
    activeVariantId && variantsList.some((v) => v.variant_id === activeVariantId)
      ? activeVariantId
      : variantsList[0]?.variant_id ?? '';
  const [selectedVariantId, setSelectedVariantId] = useState<string>(defaultVariantId);
  const selectedVariant = variantsList.find((v) => v.variant_id === selectedVariantId) ?? null;

  const liveRecorded = recordedSteps ?? result.recorded_sequence?.steps ?? [];
  const hasRecorded = liveRecorded.length > 0;
  const [sequenceSource, setSequenceSource] = useState<'automatic' | 'recorded'>(
    selectedVariant
      ? selectedVariant.is_baseline
        ? 'automatic'
        : 'recorded'
      : activeSequenceSource === 'recorded' && hasRecorded
        ? 'recorded'
        : 'automatic'
  );

  const safeVariantSlug = (name?: string) =>
    (name || '').replace(/[^\w.-]+/g, '_').replace(/^_+|_+$/g, '');

  const [filenameEdited, setFilenameEdited] = useState(false);

  // Sub-assembly selection (ON by default, persisted in ProjectSettings)
  const allSubKeys = useMemo(
    () => result.subassemblies.map((s) => s.subassembly_id || s.representative_id || s.part_no),
    [result.subassemblies]
  );
  const [includeSubassemblies, setIncludeSubassemblies] = useState<boolean>(
    result.settings.include_subassemblies ?? true
  );
  const [selectedSubIds, setSelectedSubIds] = useState<string[]>(
    result.settings.included_subassembly_ids ?? allSubKeys
  );

  // Static PDF state
  const [scope, setScope] = useState<'all' | 'step' | 'range'>('all');
  const [pageRange, setPageRange] = useState('1-5');
  const [rangeError, setRangeError] = useState<string | null>(null);
  const [staticFilename, setStaticFilename] = useState(() => {
    const slug = selectedVariant ? safeVariantSlug(selectedVariant.name) : '';
    return slug ? `${result.assembly_name}_${slug}.pdf` : `${result.assembly_name}_Assembly_Steps.pdf`;
  });

  // 3D PDF state
  const [scope3d, setScope3d] = useState<'whole' | 'step' | 'all_steps'>('all_steps');
  const [quality3d, setQuality3d] = useState<'low' | 'medium' | 'high'>('medium');
  const [includeInstrPages, setIncludeInstrPages] = useState(false);
  const [includeExplodedViews, setIncludeExplodedViews] = useState(true);
  const [filename3d, setFilename3d] = useState(() => {
    const slug = selectedVariant ? safeVariantSlug(selectedVariant.name) : '';
    return slug ? `${result.assembly_name}_${slug}_3D.pdf` : `${result.assembly_name}_3D.pdf`;
  });
  const [estimate, setEstimate] = useState<Estimate3D | null>(null);
  const [healthHints, setHealthHints] = useState<string[]>([]);
  const [sheetPreview, setSheetPreview] = useState<SheetPlanPreview | null>(null);
  const [readiness, setReadiness] = useState<ExportReadinessReport | null>(null);
  const [readinessError, setReadinessError] = useState<string | null>(null);
  const [readinessRetryKey, setReadinessRetryKey] = useState(0);
  const [warningsAcknowledged, setWarningsAcknowledged] = useState(false);
  const mountedRef = useRef(true);
  const pollTokenRef = useRef(0);

  const hasHardBlockers = readiness?.can_export === false;
  const hasReviewWarnings =
    !!readiness &&
    (readiness.unsequenced_leaf_ids.length > 0 ||
      readiness.collision_warning_steps.length > 0);
  const needsAck = hasReviewWarnings && !warningsAcknowledged;
  const exportBlocked = !readiness || !!readinessError || hasHardBlockers || needsAck;
  const latestStateHashRef = useRef<string>(result.state_hash ?? '');
  latestStateHashRef.current = result.state_hash ?? latestStateHashRef.current;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      pollTokenRef.current += 1;
    };
  }, []);

  useEffect(() => {
    onJobChange?.(exportJob);
  }, [exportJob, onJobChange]);

  useEffect(() => () => onJobChange?.(null), [onJobChange]);

  useEffect(() => {
    onReadinessLoadingChange?.(!readiness && !readinessError);
  }, [onReadinessLoadingChange, readiness, readinessError]);

  useEffect(() => () => onReadinessLoadingChange?.(false), [onReadinessLoadingChange]);

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then((d) => {
        if (d.default_output_dir) setOutputDir(d.default_output_dir);
        if (Array.isArray(d.remediation_hints)) setHealthHints(d.remediation_hints);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (mode !== '3d') return;
    fetch(`/api/export/${result.file_hash}/3d-estimate?quality=${quality3d}`)
      .then((r) => r.json())
      .then((d: Estimate3D) => setEstimate(d))
      .catch(() => {});
  }, [mode, quality3d, result.file_hash]);

  useEffect(() => {
    const ctrl = new AbortController();
    fetch(`/api/export/${result.file_hash}/sheet-plan`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sequence_source: sequenceSource,
        variant_id: selectedVariantId || null,
        include_subassemblies: includeSubassemblies,
        included_subassembly_ids: selectedSubIds,
        steps: result.steps,
        recorded_sequence:
          selectedVariant && !selectedVariant.is_baseline
            ? { steps: selectedVariant.steps }
            : recordedSteps && recordedSteps.length > 0
              ? { steps: recordedSteps }
              : null,
        clear_recorded_sequence: selectedVariant ? !!selectedVariant.is_baseline : (recordedSteps?.length ?? 0) === 0,
        settings: result.settings,
      }),
      signal: ctrl.signal,
    })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d: SheetPlanPreview) => {
        if (mountedRef.current) setSheetPreview(d);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [result.file_hash, sequenceSource, selectedVariantId, selectedVariant, includeSubassemblies, selectedSubIds, result.steps, result.recorded_sequence, result.settings, recordedSteps]);

  useEffect(() => {
    const ctrl = new AbortController();
    const stepsForCheck = selectedVariant
      ? selectedVariant.steps
      : sequenceSource === 'recorded'
        ? (recordedSteps ?? result.recorded_sequence?.steps ?? [])
        : result.steps;
    setReadiness(null);
    setReadinessError(null);
    setWarningsAcknowledged(false);
    fetch(`/api/export/${result.file_hash}/readiness`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sequence_source: sequenceSource,
        variant_id: selectedVariantId || null,
        steps: stepsForCheck,
      }),
      signal: ctrl.signal,
    })
      .then((r) => {
        if (!r.ok) throw new Error(`Readiness check failed (HTTP ${r.status}).`);
        return r.json();
      })
      .then((d: ExportReadinessReport) => {
        if (mountedRef.current) setReadiness(d);
      })
      .catch((err) => {
        if (ctrl.signal.aborted || !mountedRef.current) return;
        setReadinessError(err instanceof Error ? err.message : 'Could not verify export readiness.');
      });
    return () => ctrl.abort();
  }, [result.file_hash, sequenceSource, selectedVariantId, selectedVariant, result.steps, result.recorded_sequence, recordedSteps, readinessRetryKey]);

  const handleToggleIncludeSubs = (checked: boolean) => {
    setIncludeSubassemblies(checked);
    onUpdateSettings({ include_subassemblies: checked });
    saveUserPreferences({ include_subassemblies: checked });
  };

  const handleToggleSubId = (subKey: string) => {
    const next = selectedSubIds.includes(subKey)
      ? selectedSubIds.filter((id) => id !== subKey)
      : [...selectedSubIds, subKey];
    setSelectedSubIds(next);
    onUpdateSettings({ included_subassembly_ids: next });
  };

  const pollExportJob = async (job: JobStatus, rawFname: string) => {
    const tok = ++pollTokenRef.current;
    setExportJob(job);
    setExportedPath(null);
    const normalizedFname = rawFname.toLowerCase().endsWith('.pdf') ? rawFname : `${rawFname}.pdf`;
    while (mountedRef.current && pollTokenRef.current === tok) {
      try {
        const jr = await fetch(`/api/jobs/${job.job_id}`);
        if (!jr.ok) {
          let errDetail = `Export status check failed (HTTP ${jr.status}).`;
          try {
            const errJson = await jr.json();
            if (errJson?.detail) errDetail = String(errJson.detail);
          } catch {
            // ignore non-JSON body
          }
          if (mountedRef.current) {
            setExportJob({ ...job, status: 'error', error: errDetail, stage: 'Export failed' });
          }
          break;
        }
        const jd: JobStatus = await jr.json();
        if (!mountedRef.current || pollTokenRef.current !== tok) break;
        setExportJob(jd);
        if (jd.status === 'done') {
          if (jd.output_path) {
            setExportedPath(jd.output_path);
          } else {
            const sep = outputDir.includes('\\') ? '\\' : '/';
            setExportedPath(`${outputDir.replace(/[\\/]+$/, '')}${sep}${normalizedFname}`);
          }
          break;
        }
        if (jd.status === 'error' || jd.status === 'cancelled') break;
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Lost connection while checking export status.';
        if (mountedRef.current) {
          setExportJob({ ...job, status: 'error', error: msg, stage: 'Export polling failed' });
        }
        break;
      }
      await new Promise((r) => setTimeout(r, 300));
    }
  };

  const ensureSavedBeforeExport = async (): Promise<boolean> => {
    if (!dirty) return true;
    try {
      const ok = await onBeforeExport();
      if (!ok) {
        setRangeError('Save failed — export cancelled so your latest edits are not lost. Fix save error and retry.');
        return false;
      }
      if (typeof ok === 'string' && ok.length > 0) {
        latestStateHashRef.current = ok;
      }
      return true;
    } catch (err) {
      setRangeError(
        `Save failed (${err instanceof Error ? err.message : 'network error'}) — export cancelled.`
      );
      return false;
    }
  };

  const startStaticExport = async () => {
    setRangeError(null);
    if (scope === 'range' && !/^\s*\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)*\s*$/.test(pageRange)) {
      setRangeError("Enter valid page numbers or ranges (e.g. '1-5, 8').");
      return;
    }
    if (!(await ensureSavedBeforeExport())) return;
    const payload: Record<string, unknown> = {
      output_dir: outputDir,
      filename: staticFilename,
      lock_camera: result.settings.lock_camera,
      sequence_source: sequenceSource,
      variant_id: selectedVariantId || null,
      include_subassemblies: includeSubassemblies,
      included_subassembly_ids: selectedSubIds,
      warnings_acknowledged: warningsAcknowledged,
      state_hash: latestStateHashRef.current,
    };
    if (scope === 'step' && activeStep) payload.step_number = activeStep.step_number;
    else if (scope === 'range') payload.page_range = pageRange;

    try {
      const res = await fetch(`/api/export/${result.file_hash}/pdf-job`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setRangeError(data.detail || `Instruction PDF export rejected (HTTP ${res.status}).`);
        return;
      }
      await pollExportJob(data as JobStatus, staticFilename);
    } catch (err) {
      setRangeError(err instanceof Error ? err.message : 'Failed to start instruction PDF export.');
    }
  };

  const start3dExport = async () => {
    setRangeError(null);
    if (!(await ensureSavedBeforeExport())) return;
    const payload = {
      output_dir: outputDir,
      filename: filename3d,
      quality: quality3d,
      scope: scope3d,
      selected_step_number: activeStep?.step_number ?? null,
      include_instruction_pages: includeInstrPages,
      include_exploded_views: includeExplodedViews,
      sequence_source: sequenceSource,
      variant_id: selectedVariantId || null,
      include_subassemblies: includeSubassemblies,
      included_subassembly_ids: selectedSubIds,
      warnings_acknowledged: warningsAcknowledged,
      state_hash: latestStateHashRef.current,
    };
    try {
      const res = await fetch(`/api/export/${result.file_hash}/pdf3d-job`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg = data.detail || `3D PDF export rejected (HTTP ${res.status}).`;
        setRangeError(msg);
        setExportJob({
          job_id: 'err_3d',
          status: 'error',
          progress: 0,
          stage: '3D PDF export rejected',
          error: msg,
        });
        return;
      }
      await pollExportJob(data as JobStatus, filename3d);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to start 3D PDF export.';
      setRangeError(msg);
      setExportJob({
        job_id: 'err_3d',
        status: 'error',
        progress: 0,
        stage: '3D PDF export failed',
        error: msg,
      });
    }
  };

  const openPath = async (revealFolder: boolean) => {
    if (!exportedPath) return;
    await fetch('/api/open-path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: exportedPath, reveal_folder: revealFolder }),
    });
  };

  const exportCurrent3dPng = async () => {
    setRangeError(null);
    if (exportBlocked) return;
    if (!(await ensureSavedBeforeExport())) return;
    const rawUrl = onCapturePng ? onCapturePng() : null;
    if (!rawUrl) return;
    const img = new window.Image();
    img.onload = () => {
      const c = document.createElement('canvas');
      c.width = img.width;
      c.height = img.height;
      const ctx = c.getContext('2d');
      if (!ctx) return;
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, c.width, c.height);
      ctx.drawImage(img, 0, 0);
      const link = document.createElement('a');
      link.download = `${result.assembly_name}_3D_View.png`;
      link.href = c.toDataURL('image/png');
      link.click();
    };
    img.src = rawUrl;
  };

  const isRunning =
    exportJob &&
    exportJob.status !== 'done' &&
    exportJob.status !== 'error' &&
    exportJob.status !== 'cancelled';

  return (
    <div className="fixed inset-0 bg-black/45 flex items-center justify-center z-50">
      <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-[560px] max-h-[92vh] overflow-y-auto p-5 text-xs space-y-3.5">
        <div className="flex items-center justify-between border-b border-slate-200 pb-2.5">
          <span className="font-bold text-sm text-[#0B2A4A]">Export PDF &amp; 3D View</span>
          <button onClick={onClose} className="p-1 rounded hover:bg-slate-100">
            <X size={15} />
          </button>
        </div>

        {healthHints.length > 0 && (
          <div className="p-2 rounded bg-amber-50 border border-amber-200 text-[11px] text-amber-900">
            {healthHints.join(' • ')}
          </div>
        )}

        {/* Export format selector */}
        <div className="grid grid-cols-2 gap-2">
          <button
            onClick={() => {
              setMode('static');
              setExportJob(null);
              setExportedPath(null);
            }}
            className={`p-2.5 rounded-lg border text-left transition-all cursor-pointer ${
              mode === 'static'
                ? 'border-[#0B2A4A] bg-slate-50 ring-1 ring-[#0B2A4A]'
                : 'border-slate-200 hover:border-slate-300'
            }`}
          >
            <div className="font-bold text-[#0B2A4A] flex items-center gap-1.5">
              <Layers size={14} />
              1. Assembly instruction PDF
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              {result.settings.page_size} vector sheets &amp; BOM
            </div>
          </button>

          <button
            onClick={() => {
              setMode('3d');
              setExportJob(null);
              setExportedPath(null);
            }}
            className={`p-2.5 rounded-lg border text-left transition-all cursor-pointer ${
              mode === '3d'
                ? 'border-[#3F7CCB] bg-blue-50/70 ring-1 ring-[#3F7CCB]'
                : 'border-slate-200 hover:border-slate-300'
            }`}
          >
            <div className="font-bold text-[#0B2A4A] flex items-center gap-1.5">
              <Box size={14} className="text-[#3F7CCB]" />
              2. Interactive 3D PDF
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">Rotatable U3D model &amp; step views</div>
          </button>
        </div>

        {/* Target Build Variant selector */}
        <div>
          <div className="font-semibold text-slate-700 mb-1">Target Build Variant</div>
          {variantsList.length > 0 ? (
            <select
              value={selectedVariantId}
              disabled={!!isRunning}
              onChange={(e) => {
                const nextId = e.target.value;
                setSelectedVariantId(nextId);
                const v = variantsList.find((item) => item.variant_id === nextId);
                if (v) {
                  setSequenceSource(v.is_baseline ? 'automatic' : 'recorded');
                  if (!filenameEdited) {
                    const slug = safeVariantSlug(v.name);
                    setStaticFilename(slug ? `${result.assembly_name}_${slug}.pdf` : `${result.assembly_name}_Assembly_Steps.pdf`);
                    setFilename3d(slug ? `${result.assembly_name}_${slug}_3D.pdf` : `${result.assembly_name}_3D.pdf`);
                  }
                }
              }}
              aria-label="Target Build Variant"
              className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white font-semibold text-[#0B2A4A] disabled:opacity-50"
            >
              {variantsList.map((v) => (
                <option key={v.variant_id} value={v.variant_id}>
                  {v.name} ({v.steps.length} steps{v.is_baseline ? ' • Baseline' : ''})
                </option>
              ))}
            </select>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              <button
                onClick={() => setSequenceSource('automatic')}
                disabled={!!isRunning}
                className={`py-1.5 rounded border font-semibold ${
                  sequenceSource === 'automatic'
                    ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                    : 'bg-white border-slate-300 text-slate-700'
                }`}
              >
                Automatic
              </button>
              <button
                onClick={() => setSequenceSource('recorded')}
                disabled={!hasRecorded || !!isRunning}
                title={hasRecorded ? 'Use your recorded sequence' : 'Record a sequence first'}
                className={`py-1.5 rounded border font-semibold disabled:opacity-40 ${
                  sequenceSource === 'recorded'
                    ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                    : 'bg-white border-slate-300 text-slate-700'
                }`}
              >
                My recorded sequence
              </button>
            </div>
          )}
        </div>

        {/* Sub-Assembly Choosing Option */}
        {result.subassemblies.length > 0 && (
          <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50 space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="flex items-center gap-2 font-semibold text-[#0B2A4A] cursor-pointer">
                <input
                  type="checkbox"
                  checked={includeSubassemblies}
                  onChange={(e) => handleToggleIncludeSubs(e.target.checked)}
                />
                Include Sub-Assembly Sheets ({selectedSubIds.length}/{allSubKeys.length} selected)
              </label>
              {includeSubassemblies && (
                <div className="flex gap-2 text-[10px] font-semibold">
                  <button
                    onClick={() => {
                      setSelectedSubIds(allSubKeys);
                      onUpdateSettings({ included_subassembly_ids: allSubKeys });
                    }}
                    className="text-[#3F7CCB] hover:underline"
                  >
                    All
                  </button>
                  <button
                    onClick={() => {
                      setSelectedSubIds([]);
                      onUpdateSettings({ included_subassembly_ids: [] });
                    }}
                    className="text-slate-500 hover:underline"
                  >
                    None
                  </button>
                </div>
              )}
            </div>
            {includeSubassemblies ? (
              <div className="max-h-24 overflow-auto grid grid-cols-2 gap-1 pt-1">
                {result.subassemblies.map((sub) => {
                  const key = sub.subassembly_id || sub.representative_id || sub.part_no;
                  const checked = selectedSubIds.includes(key);
                  return (
                    <label key={key} className="flex items-center gap-1.5 text-[11px] text-slate-700 truncate">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => handleToggleSubId(key)}
                      />
                      <span className="truncate font-medium">{sub.part_no}</span>
                      <span className="text-[10px] text-slate-400">({sub.part_count}p)</span>
                    </label>
                  );
                })}
              </div>
            ) : (
              <div className="text-[10px] text-slate-500">
                Sub-assemblies remain in the Top-Level BOM and appear as single pre-assembled units in steps.
              </div>
            )}
          </div>
        )}

        {/* Live Export Preview */}
        {sheetPreview && (mode === 'static' || includeInstrPages) && (
          <div className="px-2.5 py-1.5 rounded bg-[#FBF3D5] border border-[#0B2A4A]/30 text-[11px] font-semibold text-[#0B2A4A]">
            Preview: {sheetPreview.summary_text}
          </div>
        )}

        {mode === 'static' ? (
          <div className="space-y-2.5">
            <div>
              <div className="font-semibold text-slate-700 mb-1">Sheet Scope</div>
              <div className="flex gap-2">
                {(['all', 'step', 'range'] as const).map((sc) => (
                  <button
                    key={sc}
                    onClick={() => setScope(sc)}
                    disabled={sc === 'step' && !activeStep}
                    className={`flex-1 py-1.5 rounded border font-semibold disabled:opacity-40 ${
                      scope === sc ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
                    }`}
                  >
                    {sc === 'all' ? 'All Sheets' : sc === 'step' ? 'Current Step' : 'Page Range'}
                  </button>
                ))}
              </div>
              {scope === 'range' && (
                <div className="mt-2 space-y-1">
                  <input
                    type="text"
                    value={pageRange}
                    onChange={(e) => {
                      setPageRange(e.target.value);
                      setRangeError(null);
                    }}
                    placeholder="e.g. 1-5, 19"
                    className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
                  />
                  {rangeError && <div className="text-[11px] text-red-600 font-semibold">{rangeError}</div>}
                </div>
              )}
              {scope !== 'range' && rangeError && (
                <div className="mt-1 text-[11px] text-red-600 font-semibold">{rangeError}</div>
              )}
            </div>
          </div>
        ) : (
          <div className="space-y-2.5">
            <div>
              <div className="font-semibold text-slate-700 mb-1">3D PDF Scope</div>
              <div className="flex gap-2">
                <button
                  onClick={() => setScope3d('whole')}
                  className={`flex-1 py-1.5 rounded border font-semibold ${
                    scope3d === 'whole' ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
                  }`}
                >
                  Whole Model
                </button>
                <button
                  onClick={() => setScope3d('step')}
                  disabled={!activeStep}
                  className={`flex-1 py-1.5 rounded border font-semibold disabled:opacity-40 ${
                    scope3d === 'step' ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
                  }`}
                >
                  Selected Step
                </button>
                <button
                  onClick={() => setScope3d('all_steps')}
                  className={`flex-1 py-1.5 rounded border font-semibold ${
                    scope3d === 'all_steps' ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
                  }`}
                >
                  All Steps as Views
                </button>
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1">
                <span className="font-semibold text-slate-700">Mesh Quality</span>
                {estimate && (
                  <span className="text-[11px] text-slate-600">
                    {estimate.instanced_triangles.toLocaleString()} tris • ~{estimate.estimated_size_mb} MB
                  </span>
                )}
              </div>
              <div className="flex gap-2">
                {(['low', 'medium', 'high'] as const).map((q) => (
                  <button
                    key={q}
                    onClick={() => {
                      setQuality3d(q);
                      saveUserPreferences({ quality3d: q });
                    }}
                    className={`flex-1 py-1.5 rounded border font-semibold capitalize ${
                      quality3d === q ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]' : 'bg-white border-slate-300'
                    }`}
                  >
                    {q}
                  </button>
                ))}
              </div>
              {estimate?.warning && (
                <div className="mt-1 text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-2 py-1">
                  {estimate.warning}
                </div>
              )}
            </div>

            <div className="flex items-center justify-between gap-4 pt-0.5">
              <label className="flex items-center gap-1.5 text-slate-700">
                <input
                  type="checkbox"
                  checked={includeInstrPages}
                  onChange={(e) => setIncludeInstrPages(e.target.checked)}
                />
                Include instruction pages
              </label>
              <label className="flex items-center gap-1.5 text-slate-700">
                <input
                  type="checkbox"
                  checked={includeExplodedViews}
                  onChange={(e) => setIncludeExplodedViews(e.target.checked)}
                />
                Exploded step views
              </label>
            </div>

            <div className="text-[11px] text-slate-600 bg-slate-50 border border-slate-200 rounded px-2.5 py-1.5">
              Interactive U3D models open in Adobe Acrobat / Reader (use Views menu for step visibility &amp; exploded views).
            </div>
          </div>
        )}

        {/* Pre-Export Readiness Gate (A4 + Phase 0 safety gate) */}
        {(() => {
          return (
            <>
              {readinessError && (
                <div className="px-3 py-2 rounded border border-red-300 bg-red-50 text-[11px] text-red-900 flex items-center justify-between gap-2">
                  <span>{readinessError} Exports are disabled until readiness can be verified.</span>
                  <button
                    onClick={() => setReadinessRetryKey((key) => key + 1)}
                    className="shrink-0 underline font-semibold"
                  >
                    Retry
                  </button>
                </div>
              )}
              {readiness && (
                <div
                  className={`px-3 py-2 rounded border text-[11px] space-y-1 ${
                    hasHardBlockers
                      ? 'bg-red-50 border-red-300 text-red-950'
                      : readiness.ready
                      ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                      : 'bg-amber-50 border-amber-300 text-amber-950'
                  }`}
                >
                  <div className="font-semibold flex items-center justify-between">
                    <span>
                      {readiness.ready
                        ? `Pre-Export Check Passed (${readiness.sequenced_leaf_count}/${readiness.active_leaf_count} parts sequenced)`
                        : `Pre-Export Check (${readiness.sequenced_leaf_count}/${readiness.active_leaf_count} parts sequenced)`}
                    </span>
                    <span
                      className={`text-[10px] font-bold uppercase tracking-wide ${
                        hasHardBlockers ? 'text-red-800' : readiness.ready ? 'text-emerald-700' : 'text-amber-800'
                      }`}
                    >
                      {hasHardBlockers ? 'Export Blocked' : readiness.ready ? 'Ready' : 'Warnings Present'}
                    </span>
                  </div>
                  {!readiness.ready && (
                    <ul className="list-disc pl-4 space-y-0.5 text-[10px]">
                      {(readiness.blockers ?? []).map((b, idx) => (
                        <li key={`blk-${idx}`} className="font-semibold text-red-800">
                          Blocker: {b}
                        </li>
                      ))}
                      {readiness.suppressed_leaf_count > 0 && (
                        <li>{readiness.suppressed_leaf_count} duplicate/suppressed part(s) excluded cleanly</li>
                      )}
                      {readiness.unsequenced_leaf_ids.length > 0 && (
                        <li>
                          {readiness.unsequenced_leaf_ids.length} unsequenced leaf part(s):{' '}
                          {readiness.unsequenced_part_nos.slice(0, 6).join(', ')}
                          {readiness.unsequenced_part_nos.length > 6 ? '...' : ''}
                        </li>
                      )}
                      {readiness.duplicate_leaf_ids.length > 0 && (
                        <li className="font-semibold text-red-800">
                          Duplicate sequence entries: {readiness.duplicate_leaf_ids.length}
                        </li>
                      )}
                      {readiness.unresolved_unit_ids.length > 0 && (
                        <li className="font-semibold text-red-800">
                          Unresolved assembly references: {readiness.unresolved_unit_ids.length}
                        </li>
                      )}
                      {readiness.collision_warning_steps.length > 0 && (
                        <li>
                          Path/clearance warning(s):{' '}
                          {readiness.collision_warning_steps.map((s, idx) => (
                            <React.Fragment key={`col-${s.step_number}-${idx}`}>
                              {idx > 0 ? '; ' : ''}
                              {onJumpToStep ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    onJumpToStep(s.step_number, s.parts?.[0]);
                                    onClose();
                                  }}
                                  className="underline font-semibold hover:text-[#3F7CCB]"
                                >
                                  S{s.step_number} ({s.parts.slice(0, 3).join(', ')}{s.parts.length > 3 ? '…' : ''})
                                </button>
                              ) : (
                                `S${s.step_number} (${s.parts.slice(0, 3).join(', ')}${s.parts.length > 3 ? '…' : ''})`
                              )}
                            </React.Fragment>
                          ))}
                        </li>
                      )}
                      {readiness.unchecked_steps.length > 0 && (
                        <li>
                          Fresh validation required for unchecked path(s):{' '}
                          {readiness.unchecked_steps.slice(0, 5).map((s, idx) => (
                            <React.Fragment key={`unchk-${s.step_number}-${idx}`}>
                              {idx > 0 ? '; ' : ''}
                              {onJumpToStep ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    onJumpToStep(s.step_number, s.parts?.[0]);
                                    onClose();
                                  }}
                                  className="underline font-semibold hover:text-[#3F7CCB]"
                                >
                                  S{s.step_number} ({s.parts.slice(0, 2).join(', ')})
                                </button>
                              ) : (
                                `S${s.step_number} (${s.parts.slice(0, 2).join(', ')})`
                              )}
                            </React.Fragment>
                          ))}
                        </li>
                      )}
                      {readiness.blank_title_steps.length > 0 && (
                        <li>
                          Blank step title in{' '}
                          {readiness.blank_title_steps.map((s, idx) => (
                            <React.Fragment key={`blktitle-${s.step_number}-${idx}`}>
                              {idx > 0 ? ', ' : ''}
                              {onJumpToStep ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    onJumpToStep(s.step_number);
                                    onClose();
                                  }}
                                  className="underline font-semibold hover:text-[#3F7CCB]"
                                >
                                  S{s.step_number}
                                </button>
                              ) : (
                                `S${s.step_number}`
                              )}
                            </React.Fragment>
                          ))}{' '}
                          (auto-named on export)
                        </li>
                      )}
                    </ul>
                  )}
                  {hasReviewWarnings && !hasHardBlockers && (
                    <label className="mt-1.5 pt-1.5 border-t border-amber-300/70 flex items-center gap-2 font-semibold text-[#0B2A4A] cursor-pointer">
                      <input
                        type="checkbox"
                        checked={warningsAcknowledged}
                        onChange={(e) => setWarningsAcknowledged(e.target.checked)}
                      />
                      <span>Acknowledge warnings and export anyway (recorded in PDF metadata)</span>
                    </label>
                  )}
                </div>
              )}
              {rangeError && (
                <div className="px-2.5 py-1.5 rounded bg-red-50 border border-red-300 text-[11px] font-semibold text-red-800">
                  {rangeError}
                </div>
              )}

              {/* Output Folder & Filename */}
              <div className="grid grid-cols-1 gap-2">
                <div>
                  <div className="font-semibold text-slate-700 mb-1">Output Folder</div>
                  <div className="flex gap-1.5">
                    <input
                      type="text"
                      value={outputDir}
                      onChange={(e) => setOutputDir(e.target.value)}
                      className="flex-1 px-2.5 py-1.5 border border-slate-300 rounded"
                    />
                    {window.electronAPI && (
                      <button
                        onClick={async () => {
                          const dir = await window.electronAPI?.selectFolder();
                          if (dir) setOutputDir(dir);
                        }}
                        className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 flex items-center gap-1"
                      >
                        <FolderOpen size={13} />
                        Browse
                      </button>
                    )}
                  </div>
                </div>

                <div>
                  <div className="font-semibold text-slate-700 mb-1">PDF Filename</div>
                  <input
                    type="text"
                    value={mode === '3d' ? filename3d : staticFilename}
                    onChange={(e) => {
                      setFilenameEdited(true);
                      if (mode === '3d') setFilename3d(e.target.value);
                      else setStaticFilename(e.target.value);
                    }}
                    className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
                  />
                </div>
              </div>

              {/* Terminal export errors stay in the modal; active progress is shown globally. */}
              {exportJob && !isRunning && exportJob.status !== 'done' && (
                <div
                  className={`p-2.5 rounded border space-y-1.5 ${
                    exportJob.status === 'cancelled'
                      ? 'bg-amber-50 border-amber-200'
                      : exportJob.status === 'error'
                      ? 'bg-red-50 border-red-200'
                      : 'bg-slate-50 border-slate-200'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold text-[#0B2A4A] break-all">
                      {exportJob.status === 'error'
                        ? `Error: ${exportJob.error}`
                        : exportJob.status === 'cancelled'
                        ? `Export cancelled at ${exportJob.progress}% — adjust options and retry.`
                        : exportJob.stage}
                    </span>
                  </div>
                </div>
              )}

              {/* Success Panel */}
              {exportJob?.status === 'done' && exportedPath && (
                <div className="p-2.5 rounded bg-emerald-50 border border-emerald-200 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-emerald-800 flex items-center gap-1.5">
                      <CheckCircle2 size={14} />
                      Export complete
                    </span>
                    <div className="flex gap-1.5">
                      <button
                        onClick={() => openPath(false)}
                        className="px-2.5 py-1 rounded bg-white border border-emerald-300 text-emerald-900 font-semibold flex items-center gap-1 hover:bg-emerald-100"
                      >
                        <ExternalLink size={12} />
                        Open file
                      </button>
                      <button
                        onClick={() => openPath(true)}
                        className="px-2.5 py-1 rounded bg-white border border-emerald-300 text-emerald-900 font-semibold flex items-center gap-1 hover:bg-emerald-100"
                      >
                        <FolderOpen size={12} />
                        Open folder
                      </button>
                    </div>
                  </div>
                </div>
              )}

              <div className="flex items-center justify-between pt-2 border-t border-slate-200">
                <div className="flex gap-1.5">
                  <button
                    onClick={exportCurrent3dPng}
                    disabled={!!isRunning || exportBlocked}
                    className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-semibold flex items-center gap-1 disabled:opacity-45 disabled:cursor-not-allowed"
                    title="Export current 3D camera view as PNG"
                  >
                    <Image size={13} />
                    3D PNG
                  </button>
                  <button
                    disabled={exportBlocked || !!isRunning}
                    onClick={async () => {
                      if (!(await ensureSavedBeforeExport())) return;
                      const variantParam = selectedVariantId ? `&variant_id=${encodeURIComponent(selectedVariantId)}` : '';
                      window.open(
                        `/api/export/${result.file_hash}/interactive-html?sequence_source=${sequenceSource}${variantParam}&output_dir=${encodeURIComponent(outputDir)}&warnings_acknowledged=${warningsAcknowledged}&state_hash=${encodeURIComponent(latestStateHashRef.current)}`,
                        '_blank'
                      );
                    }}
                    className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-semibold flex items-center gap-1 disabled:opacity-45"
                    title="Export standalone offline interactive 3D HTML"
                  >
                    <Globe size={13} />
                    3D HTML
                  </button>
                  <button
                    disabled={exportBlocked || !!isRunning}
                    onClick={async () => {
                      if (!(await ensureSavedBeforeExport())) return;
                      window.open(`/api/export/${result.file_hash}/bundle?warnings_acknowledged=${warningsAcknowledged}&state_hash=${encodeURIComponent(latestStateHashRef.current)}`, '_blank');
                    }}
                    className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-semibold flex items-center gap-1 disabled:opacity-45"
                    title="Download portable .stepasm project archive"
                  >
                    <FileDown size={13} />
                    .stepasm
                  </button>
                </div>
                <button
                  onClick={mode === '3d' ? start3dExport : startStaticExport}
                  disabled={!!isRunning || exportBlocked}
                  className="px-4 py-1.5 rounded bg-[#E4572E] hover:bg-[#cc4a23] text-white font-semibold flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                >
                  <FileDown size={14} />
                  {dirty
                    ? mode === '3d'
                      ? 'Save & Export 3D PDF'
                      : 'Save & Export PDF'
                    : mode === '3d'
                      ? 'Export Interactive 3D PDF'
                      : 'Generate Instruction PDF'}
                </button>
              </div>
            </>
          );
        })()}
      </div>
    </div>
  );
};
