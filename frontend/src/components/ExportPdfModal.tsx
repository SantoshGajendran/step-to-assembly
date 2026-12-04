import React, { useEffect, useState } from 'react';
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
import type { AssemblyStep, ImportResult, JobStatus } from '../types';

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

export const ExportPdfModal: React.FC<{
  result: ImportResult;
  activeStep: AssemblyStep | null;
  projectId?: string | null;
  initialMode?: 'static' | '3d';
  initialScope?: 'all' | 'step' | 'selected' | 'range';
  dirty?: boolean;
  onBeforeExport?: () => Promise<void>;
  onClose: () => void;
}> = ({
  result,
  activeStep,
  projectId,
  initialMode = 'static',
  initialScope,
  dirty,
  onBeforeExport,
  onClose,
}) => {
  const [mode, setMode] = useState<'static' | '3d'>(initialMode);

  // Shared folder & job state (remember last output folder)
  const [outputDir, setOutputDir] = useState(
    () => localStorage.getItem('step2asm_last_export_dir') || 'output'
  );
  const [exportJob, setExportJob] = useState<JobStatus | null>(null);
  const [exportedPath, setExportedPath] = useState<string | null>(null);

  const hasRecorded = (result.recorded_sequence?.steps?.length ?? 0) > 0;
  const [sequenceSource, setSequenceSource] = useState<'automatic' | 'recorded'>(
    hasRecorded ? 'recorded' : 'automatic'
  );
  const activeList =
    sequenceSource === 'recorded' && hasRecorded
      ? result.recorded_sequence!.steps
      : result.steps;

  // 1. Assembly instruction PDF (static) state
  const [scope, setScope] = useState<'all' | 'step' | 'selected' | 'range'>(
    initialScope ?? (activeStep ? 'step' : 'all')
  );
  const [selectedStepIds, setSelectedStepIds] = useState<Set<string>>(() =>
    new Set(activeStep?.step_id ? [activeStep.step_id] : [])
  );
  const [separateFiles, setSeparateFiles] = useState(false);
  const [collisionMode, setCollisionMode] = useState<'ask' | 'revision' | 'overwrite'>('revision');
  const [collisionPromptPath, setCollisionPromptPath] = useState<string | null>(null);
  const [exportPng, setExportPng] = useState(false);
  const [exportSvg, setExportSvg] = useState(false);
  const [exportCsv, setExportCsv] = useState(false);
  const [pageRange, setPageRange] = useState('1-5');
  const [staticFilename, setStaticFilename] = useState(`${result.assembly_name}_Assembly_Steps.pdf`);

  // Live preview state
  const [previewData, setPreviewData] = useState<{
    png_base64: string;
    suggested_filename: string;
    warnings: string[];
    sheet_label: string;
    settings_snapshot: Record<string, unknown>;
  } | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  // 2. Interactive 3D PDF state
  const [scope3d, setScope3d] = useState<'whole' | 'step' | 'all_steps'>('all_steps');
  const [quality3d, setQuality3d] = useState<'low' | 'medium' | 'high'>('medium');
  const [includeInstrPages, setIncludeInstrPages] = useState(false);
  const [includeExplodedViews, setIncludeExplodedViews] = useState(true);
  const [filename3d, setFilename3d] = useState(`${result.assembly_name}_3D.pdf`);
  const [estimate, setEstimate] = useState<Estimate3D | null>(null);

  useEffect(() => {
    localStorage.setItem('step2asm_last_export_dir', outputDir);
  }, [outputDir]);

  useEffect(() => {
    if (localStorage.getItem('step2asm_last_export_dir')) return;
    fetch('/api/health')
      .then((r) => r.json())
      .then((d) => {
        if (d.default_output_dir) setOutputDir(d.default_output_dir);
      })
      .catch(() => {});
  }, []);

  const previewStepId =
    scope === 'step'
      ? activeStep?.step_id
      : scope === 'selected'
      ? Array.from(selectedStepIds)[0]
      : activeStep?.step_id ?? activeList[0]?.step_id;

  useEffect(() => {
    if (mode !== 'static' || !previewStepId) return;
    let cancelled = false;
    setPreviewLoading(true);
    setPreviewError(null);
    fetch(`/api/export/${result.file_hash}/step-preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        step_id: previewStepId,
        sequence_source: sequenceSource,
        lock_camera: result.settings.lock_camera,
      }),
    })
      .then(async (r) => {
        if (!r.ok) throw new Error(await r.text());
        return r.json();
      })
      .then((d) => {
        if (cancelled) return;
        setPreviewData(d);
        if (scope === 'step' && d.suggested_filename) {
          setStaticFilename(d.suggested_filename);
        }
      })
      .catch((e) => {
        if (!cancelled) setPreviewError(String(e));
      })
      .finally(() => {
        if (!cancelled) setPreviewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mode, previewStepId, sequenceSource, scope, result.file_hash, result.settings.lock_camera]);

  useEffect(() => {
    if (mode !== '3d') return;
    fetch(`/api/export/${result.file_hash}/3d-estimate?quality=${quality3d}`)
      .then((r) => r.json())
      .then((d: Estimate3D) => setEstimate(d))
      .catch(() => {});
  }, [mode, quality3d, result.file_hash]);

  const pollExportJob = async (job: JobStatus) => {
    setExportJob(job);
    setExportedPath(null);
    while (true) {
      const jr = await fetch(`/api/jobs/${job.job_id}`);
      const jd: JobStatus = await jr.json();
      setExportJob(jd);
      if (jd.status === 'done') {
        const sep = outputDir.includes('\\') ? '\\' : '/';
        const fname = mode === '3d' ? filename3d : staticFilename;
        setExportedPath(
          jd.export_info?.pdf_path || `${outputDir.replace(/[\\/]+$/, '')}${sep}${fname}`
        );
        break;
      }
      if (jd.status === 'error' || jd.status === 'cancelled') break;
      await new Promise((r) => setTimeout(r, 300));
    }
  };

  const runStepsExport = async (overrideCollision?: 'overwrite' | 'revision') => {
    if (dirty && onBeforeExport) await onBeforeExport();
    setCollisionPromptPath(null);
    const effCollision = overrideCollision ?? collisionMode;
    if (effCollision === 'ask' && !separateFiles) {
      const chk = await fetch(
        `/api/export/${result.file_hash}/check-collision?output_dir=${encodeURIComponent(
          outputDir
        )}&filename=${encodeURIComponent(staticFilename)}`
      );
      if (chk.ok) {
        const d = await chk.json();
        if (d.exists) {
          setCollisionPromptPath(d.path);
          return;
        }
      }
    }

    const payload: Record<string, unknown> = {
      output_dir: outputDir,
      filename: staticFilename,
      lock_camera: result.settings.lock_camera,
      sequence_source: sequenceSource,
      separate_files: separateFiles,
      collision_mode: effCollision === 'ask' ? 'revision' : effCollision,
      export_png: exportPng,
      export_svg: exportSvg,
      export_csv: exportCsv,
      project_id: projectId ?? null,
    };
    if (scope === 'step' && activeStep?.step_id) payload.step_id = activeStep.step_id;
    else if (scope === 'selected') payload.step_ids = Array.from(selectedStepIds);
    else if (scope === 'range') payload.page_range = pageRange;

    const res = await fetch(`/api/export/${result.file_hash}/steps-job`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    await pollExportJob(await res.json());
  };

  const startStaticExport = () => runStepsExport();

  const start3dExport = async () => {
    if (dirty && onBeforeExport) await onBeforeExport();
    const payload = {
      output_dir: outputDir,
      filename: filename3d,
      quality: quality3d,
      scope: scope3d,
      selected_step_number: activeStep?.step_number ?? null,
      include_instruction_pages: includeInstrPages,
      include_exploded_views: includeExplodedViews,
      sequence_source: sequenceSource,
    };
    const res = await fetch(`/api/export/${result.file_hash}/pdf3d-job`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    await pollExportJob(await res.json());
  };

  const cancelCurrentJob = async () => {
    if (!exportJob) return;
    await fetch(`/api/jobs/${exportJob.job_id}/cancel`, { method: 'POST' });
  };

  const openPath = async (revealFolder: boolean) => {
    if (!exportedPath) return;
    await fetch('/api/open-path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: exportedPath, reveal_folder: revealFolder }),
    });
  };

  const exportCurrent3dPng = () => {
    const canvas = document.querySelector('canvas');
    if (!canvas) return;
    const link = document.createElement('a');
    link.download = `${result.assembly_name}_3D_View.png`;
    link.href = canvas.toDataURL('image/png');
    link.click();
  };

  const isRunning =
    exportJob &&
    exportJob.status !== 'done' &&
    exportJob.status !== 'error' &&
    exportJob.status !== 'cancelled';

  return (
    <div className="fixed inset-0 bg-black/45 flex items-center justify-center z-50">
      <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-[860px] max-w-[96vw] max-h-[92vh] overflow-y-auto p-5 text-xs space-y-3.5">
        <div className="flex items-center justify-between border-b border-slate-200 pb-2.5">
          <span className="font-bold text-sm text-[#0B2A4A]">Export PDF &amp; 3D View</span>
          <button onClick={onClose} className="p-1 rounded hover:bg-slate-100">
            <X size={15} />
          </button>
        </div>

        {/* Two clearly separate export options */}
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
            <div className="text-[11px] text-slate-500 mt-0.5">Static A3 vector sheets &amp; BOM</div>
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

        {/* Sequence source selector */}
        <div>
          <div className="font-semibold text-slate-700 mb-1">Sequence source</div>
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={() => setSequenceSource('automatic')}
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
              disabled={!hasRecorded}
              title={hasRecorded ? 'Use your clicked sequence' : 'Record a sequence first'}
              className={`py-1.5 rounded border font-semibold disabled:opacity-40 ${
                sequenceSource === 'recorded'
                  ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                  : 'bg-white border-slate-300 text-slate-700'
              }`}
            >
              My clicked sequence
            </button>
          </div>
        </div>

        {mode === 'static' ? (
          activeList.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-600 bg-slate-50 border border-dashed border-slate-300 rounded-lg">
              No steps in sequence. <strong>Create a step first</strong> before exporting a step sheet.
            </div>
          ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-2.5">
              <div>
                <div className="font-semibold text-slate-700 mb-1">Sheet Scope</div>
                <div className="grid grid-cols-2 gap-1.5">
                  {(
                    [
                      ['step', 'This Step'],
                      ['selected', 'Selected Steps'],
                      ['range', 'Page Range'],
                      ['all', 'All Steps'],
                    ] as const
                  ).map(([sc, lbl]) => (
                    <button
                      key={sc}
                      onClick={() => setScope(sc)}
                      disabled={sc === 'step' && !activeStep}
                      className={`py-1.5 px-2 rounded border font-semibold disabled:opacity-40 ${
                        scope === sc
                          ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                          : 'bg-white border-slate-300'
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                {scope === 'range' && (
                  <input
                    type="text"
                    value={pageRange}
                    onChange={(e) => setPageRange(e.target.value)}
                    placeholder="e.g. 1-5, 19"
                    className="mt-2 w-full px-2.5 py-1.5 border border-slate-300 rounded"
                  />
                )}
                {scope === 'selected' && (
                  <div className="mt-2 max-h-28 overflow-y-auto border border-slate-200 rounded p-1.5 space-y-0.5 bg-slate-50">
                    {activeList.map((st, i) => {
                      const sid = st.step_id ?? String(i);
                      return (
                        <label key={sid} className="flex items-center gap-1.5 text-[11px]">
                          <input
                            type="checkbox"
                            checked={selectedStepIds.has(sid)}
                            onChange={(e) => {
                              const next = new Set(selectedStepIds);
                              if (e.target.checked) next.add(sid);
                              else next.delete(sid);
                              setSelectedStepIds(next);
                            }}
                          />
                          <span className="truncate">
                            S{i + 1}: {st.title}
                          </span>
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>

              {(scope === 'all' || scope === 'selected') && (
                <label className="flex items-center justify-between text-[11px] bg-slate-50 p-2 rounded border border-slate-200">
                  <span>Output mode</span>
                  <select
                    value={separateFiles ? 'separate' : 'combined'}
                    onChange={(e) => setSeparateFiles(e.target.value === 'separate')}
                    className="px-2 py-0.5 border border-slate-300 rounded bg-white"
                  >
                    <option value="combined">One combined PDF</option>
                    <option value="separate">Separate PDF per step</option>
                  </select>
                </label>
              )}

              <label className="flex items-center justify-between text-[11px] bg-slate-50 p-2 rounded border border-slate-200">
                <span>If file exists</span>
                <select
                  value={collisionMode}
                  onChange={(e) =>
                    setCollisionMode(e.target.value as 'ask' | 'revision' | 'overwrite')
                  }
                  className="px-2 py-0.5 border border-slate-300 rounded bg-white"
                >
                  <option value="revision">Add revision suffix (_rev2)</option>
                  <option value="ask">Ask before overwriting</option>
                  <option value="overwrite">Overwrite existing</option>
                </select>
              </label>

              <div>
                <div className="font-semibold text-slate-700 mb-1">Optional extras</div>
                <div className="flex gap-3 text-[11px]">
                  <label className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={exportPng}
                      onChange={(e) => setExportPng(e.target.checked)}
                    />
                    PNG
                  </label>
                  <label className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={exportSvg}
                      onChange={(e) => setExportSvg(e.target.checked)}
                    />
                    SVG
                  </label>
                  <label className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={exportCsv}
                      onChange={(e) => setExportCsv(e.target.checked)}
                    />
                    Step BOM CSV
                  </label>
                </div>
              </div>
            </div>

            {/* Live Preview Pane */}
            <div className="border border-slate-200 rounded-lg p-2.5 bg-slate-50 flex flex-col">
              <div className="flex items-center justify-between mb-1.5">
                <span className="font-bold text-[#0B2A4A]">Sheet Preview</span>
                {previewData?.sheet_label && (
                  <span className="text-[10px] font-semibold text-slate-500">
                    Sheet {previewData.sheet_label}
                  </span>
                )}
              </div>
              <div className="flex-1 min-h-[210px] bg-white border border-slate-200 rounded flex items-center justify-center overflow-hidden">
                {previewLoading ? (
                  <span className="text-slate-400">Rendering preview...</span>
                ) : previewError ? (
                  <span className="text-red-600 p-2 text-[11px]">{previewError}</span>
                ) : previewData?.png_base64 ? (
                  <img
                    src={`data:image/png;base64,${previewData.png_base64}`}
                    alt="Sheet preview"
                    className="max-w-full max-h-[240px] object-contain"
                  />
                ) : (
                  <span className="text-slate-400">Select a step to preview</span>
                )}
              </div>
              {previewData && previewData.warnings.length > 0 && (
                <div className="mt-1.5 text-[10px] text-amber-800 bg-amber-50 border border-amber-200 rounded p-1.5">
                  {previewData.warnings.map((w, i) => (
                    <div key={i}>⚠ {w}</div>
                  ))}
                </div>
              )}
            </div>
          </div>
          )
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
                    onClick={() => setQuality3d(q)}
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
              Colours: <span className="font-semibold text-[#3F7CCB]">Blue</span> = new,{' '}
              <span className="font-semibold text-slate-500">Grey</span> = installed,{' '}
              <span className="font-semibold text-[#6482AD]">Light blue</span> = base part.
            </div>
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
              onChange={(e) =>
                mode === '3d' ? setFilename3d(e.target.value) : setStaticFilename(e.target.value)
              }
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
            />
          </div>
        </div>

        {/* Collision prompt */}
        {collisionPromptPath && (
          <div className="p-2.5 rounded bg-amber-50 border border-amber-300 text-amber-900 space-y-2">
            <div className="font-semibold">File already exists: {collisionPromptPath}</div>
            <div className="flex gap-2">
              <button
                onClick={() => runStepsExport('revision')}
                className="px-2.5 py-1 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Save as revision (_rev)
              </button>
              <button
                onClick={() => runStepsExport('overwrite')}
                className="px-2.5 py-1 rounded border border-amber-500 bg-white font-semibold"
              >
                Overwrite
              </button>
              <button
                onClick={() => setCollisionPromptPath(null)}
                className="px-2.5 py-1 rounded border border-slate-300 bg-white"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Progress Bar */}
        {exportJob && (
          <div className="p-2.5 rounded bg-slate-50 border border-slate-200 space-y-1.5">
            <div className="w-full h-2 bg-slate-200 rounded overflow-hidden">
              <div className="h-full bg-[#3F7CCB] transition-all" style={{ width: `${exportJob.progress}%` }} />
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-[#0B2A4A] break-all">
                {exportJob.status === 'error'
                  ? `Error: ${exportJob.error}`
                  : `${exportJob.stage} (${exportJob.progress}%)`}
              </span>
              {isRunning && (
                <button
                  onClick={cancelCurrentJob}
                  className="px-2 py-0.5 rounded bg-red-100 text-red-700 font-semibold shrink-0"
                >
                  Cancel
                </button>
              )}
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
                {exportJob.export_info?.elapsed_ms !== undefined && (
                  <span className="text-[10px] font-normal text-emerald-700">
                    ({(exportJob.export_info.elapsed_ms / 1000).toFixed(2)}s)
                  </span>
                )}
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
                  Show in folder
                </button>
              </div>
            </div>
            {exportJob.export_info?.step_results && exportJob.export_info.step_results.length > 0 && (
              <div className="max-h-24 overflow-y-auto space-y-0.5 border-t border-emerald-200 pt-1.5 text-[10px]">
                {exportJob.export_info.step_results.map((sr) => (
                  <div key={sr.step_id} className="flex items-center justify-between gap-2">
                    <span className="truncate">{sr.title}</span>
                    <span
                      className={
                        sr.status === 'ok'
                          ? 'text-emerald-700 font-semibold'
                          : 'text-red-600 font-semibold'
                      }
                    >
                      {sr.status === 'ok' ? (sr.cached ? 'Cached' : 'OK') : `Error: ${sr.error}`}
                    </span>
                  </div>
                ))}
              </div>
            )}
            {mode === '3d' && (
              <div className="text-[11px] text-emerald-900">
                Viewer support: <strong>Adobe Acrobat / Reader</strong> renders interactive 3D rotation &amp; step
                views; Chrome, Edge, Preview &amp; pdf.js show the poster preview. A standalone{' '}
                <strong>_3D_Interactive.html</strong> was saved in the same folder.
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-between pt-2 border-t border-slate-200">
          <div className="flex gap-1.5">
            <button
              onClick={exportCurrent3dPng}
              className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-semibold flex items-center gap-1"
              title="Export current 3D camera view as PNG"
            >
              <Image size={13} />
              3D PNG
            </button>
            <a
              href={`/api/export/${result.file_hash}/interactive-html`}
              className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-semibold flex items-center gap-1"
              title="Export standalone offline interactive 3D HTML"
            >
              <Globe size={13} />
              3D HTML
            </a>
          </div>
          <button
            onClick={mode === '3d' ? start3dExport : startStaticExport}
            disabled={!!isRunning}
            className="px-4 py-1.5 rounded bg-[#E4572E] hover:bg-[#cc4a23] text-white font-semibold flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
          >
            <FileDown size={14} />
            {mode === '3d' ? 'Export Interactive 3D PDF' : 'Generate Instruction PDF'}
          </button>
        </div>
      </div>
    </div>
  );
};
