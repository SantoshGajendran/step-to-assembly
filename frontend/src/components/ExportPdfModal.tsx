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
} from 'lucide-react';
import type { AssemblyStep, BuildVariant, ExportReadinessReport, ImportResult, JobStatus, ProjectSettings } from '../types';
import { downloadCanvasSnapshot } from '../utils/canvasCapture';
import { saveUserPreferences } from '../utils/preferences';
import { ExportReadinessBanner } from './export/ExportReadinessBanner';
import { StaticSheetOptions } from './export/StaticSheetOptions';
import { Estimate3D, ThreeDPdfOptions } from './export/ThreeDPdfOptions';
import { ModalShell, Select } from './ui';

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
  const isEditingSelectedVariant = Boolean(
    selectedVariant && selectedVariant.variant_id === (activeVariantId || variantsList[0]?.variant_id)
  );
  const liveSelectedVariantSteps = useMemo(() => {
    if (!selectedVariant) {
      return activeSequenceSource === 'recorded' ? liveRecorded : result.steps;
    }
    if (isEditingSelectedVariant) {
      return selectedVariant.is_baseline ? result.steps : liveRecorded.length > 0 ? liveRecorded : selectedVariant.steps;
    }
    return selectedVariant.steps;
  }, [selectedVariant, isEditingSelectedVariant, activeSequenceSource, result.steps, liveRecorded]);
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

  const isRunning =
    exportJob &&
    exportJob.status !== 'done' &&
    exportJob.status !== 'error' &&
    exportJob.status !== 'cancelled';
  const isRunningRef = useRef(false);
  isRunningRef.current = Boolean(isRunning);

  useEffect(() => {
    onJobChange?.(exportJob);
  }, [exportJob, onJobChange]);

  useEffect(() => () => {
    if (!isRunningRef.current) onJobChange?.(null);
  }, [onJobChange]);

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
    const ctrl = new AbortController();
    fetch(`/api/export/${result.file_hash}/3d-estimate?quality=${quality3d}`, {
      signal: ctrl.signal,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: Estimate3D | null) => {
        if (d && mountedRef.current && !ctrl.signal.aborted) setEstimate(d);
      })
      .catch(() => {});
    return () => ctrl.abort();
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
            ? { steps: liveSelectedVariantSteps }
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
  }, [result.file_hash, sequenceSource, selectedVariantId, selectedVariant, liveSelectedVariantSteps, includeSubassemblies, selectedSubIds, result.steps, result.recorded_sequence, result.settings, recordedSteps]);

  useEffect(() => {
    const ctrl = new AbortController();
    const stepsForCheck = selectedVariant
      ? liveSelectedVariantSteps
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
  }, [result.file_hash, sequenceSource, selectedVariantId, selectedVariant, liveSelectedVariantSteps, result.steps, result.recorded_sequence, recordedSteps, readinessRetryKey]);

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

  const validatePdfFilename = (name: string): string | null => {
    const trimmed = name.trim();
    if (!trimmed) return 'Enter a file name before exporting.';
    if (/[\\/:*?"<>|]/.test(trimmed)) return 'File name cannot contain \\ / : * ? " < > |';
    return null;
  };

  const startStaticExport = async () => {
    setRangeError(null);
    const fnameErr = validatePdfFilename(staticFilename);
    if (fnameErr) {
      setRangeError(fnameErr);
      return;
    }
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
    const fnameErr = validatePdfFilename(filename3d);
    if (fnameErr) {
      setRangeError(fnameErr);
      return;
    }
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
    try {
      const r = await fetch('/api/open-path', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: exportedPath, reveal_folder: revealFolder }),
      });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        setRangeError(d.detail || 'Could not open the exported file location.');
      }
    } catch {
      setRangeError('Could not reach the server to open the file.');
    }
  };

  const exportCurrent3dPng = async () => {
    setRangeError(null);
    if (exportBlocked) return;
    if (!(await ensureSavedBeforeExport())) return;
    await downloadCanvasSnapshot(onCapturePng ?? null, `${result.assembly_name}_3D_View.png`);
  };

  return (
    <ModalShell
      title="Export PDF & 3D View"
      onClose={onClose}
      closeLabel="Close export dialog"
      maxWidthClass="max-w-xl"
      bodyClassName="p-4 sm:p-5 overflow-y-auto flex-1 text-xs space-y-3.5"
    >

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
          <div className="font-semibold text-[var(--color-text-muted)] mb-1">Build to export</div>
          {variantsList.length > 0 ? (
            <Select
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
              aria-label="Build to export"
              className="w-full font-semibold text-[var(--color-brand)]"
            >
              {variantsList.map((v) => (
                <option key={v.variant_id} value={v.variant_id}>
                  {v.name} ({v.steps.length} steps{v.is_baseline ? ' • Auto' : ''})
                </option>
              ))}
            </Select>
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
          <StaticSheetOptions
            scope={scope}
            activeStep={activeStep}
            pageRange={pageRange}
            rangeError={rangeError}
            onChangeScope={setScope}
            onChangePageRange={(val) => {
              setPageRange(val);
              setRangeError(null);
            }}
          />
        ) : (
          <ThreeDPdfOptions
            scope3d={scope3d}
            quality3d={quality3d}
            includeInstrPages={includeInstrPages}
            includeExplodedViews={includeExplodedViews}
            activeStep={activeStep}
            estimate={estimate}
            onChangeScope3d={setScope3d}
            onChangeQuality3d={(q) => {
              setQuality3d(q);
              saveUserPreferences({ quality3d: q });
            }}
            onChangeIncludeInstrPages={setIncludeInstrPages}
            onChangeIncludeExplodedViews={setIncludeExplodedViews}
          />
        )}

        <ExportReadinessBanner
          readiness={readiness}
          readinessError={readinessError}
          hasHardBlockers={hasHardBlockers}
          hasReviewWarnings={hasReviewWarnings}
          warningsAcknowledged={warningsAcknowledged}
          onAcknowledgeWarnings={setWarningsAcknowledged}
          onRetryReadiness={() => setReadinessRetryKey((key) => key + 1)}
          onJumpToStep={onJumpToStep}
          onCloseModal={onClose}
        />
              {rangeError && (
                <div className="px-2.5 py-1.5 rounded bg-red-50 border border-red-300 text-[11px] font-semibold text-red-800">
                  {rangeError}
                </div>
              )}

              {/* Output Folder & Filename */}
              <div className="grid grid-cols-1 gap-2">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1" htmlFor="export-output-dir">
                    Output Folder
                  </label>
                  <input
                    id="export-output-dir"
                    type="text"
                    readOnly
                    value={outputDir}
                    aria-describedby="export-output-dir-hint"
                    className="w-full px-2.5 py-1.5 border border-slate-200 bg-slate-50 text-slate-600 rounded"
                  />
                  <div id="export-output-dir-hint" className="text-[11px] text-slate-500 mt-0.5">
                    Exports are written directly to the configured server output directory.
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
    </ModalShell>
  );
};
