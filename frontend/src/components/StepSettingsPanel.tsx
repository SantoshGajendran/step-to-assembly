import React, { useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Camera,
  Copy,
  FileDown,
  Plus,
  Redo2,
  RotateCcw,
  Trash2,
  Undo2,
} from 'lucide-react';
import type {
  AssemblyNode,
  AssemblyStep,
  ProjectSettings,
  StepConfig,
  StepPart,
} from '../types';
import {
  computeStepWarnings,
  copyStepConfigFields,
  getEffectivePartDirection,
  getEffectivePartDistance,
  makeDefaultStepConfig,
  type CopyCategory,
} from '../utils/stepStore';

const AXES: { label: string; vec: [number, number, number] }[] = [
  { label: '+X', vec: [1, 0, 0] },
  { label: '-X', vec: [-1, 0, 0] },
  { label: '+Y', vec: [0, 1, 0] },
  { label: '-Y', vec: [0, -1, 0] },
  { label: '+Z', vec: [0, 0, 1] },
  { label: '-Z', vec: [0, 0, -1] },
];

import type { WhyOrderData } from './StepEditorPanel';

type SettingsTab = 'content' | 'parts' | 'display' | 'camera' | 'sheet' | 'why';

export const StepSettingsPanel: React.FC<{
  step: AssemblyStep;
  stepIndex: number;
  totalSteps: number;
  allSteps: AssemblyStep[];
  allUnits: AssemblyNode[];
  modelDiagonal: number;
  projectSettings?: ProjectSettings | null;
  whyOrder?: WhyOrderData | null;
  makeStepPart: (u: AssemblyNode) => StepPart;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onUpdateStep: (updated: AssemblyStep) => void;
  onApplyConfigToSteps: (targetStepIds: string[], categories: CopyCategory[]) => void;
  onSaveCurrentCamera?: () => void;
  onPickCustomDir?: (unitId: string) => void;
  onExportThisStep?: (stepId: string) => void;
}> = ({
  step,
  stepIndex,
  totalSteps,
  allSteps,
  allUnits,
  modelDiagonal,
  projectSettings,
  whyOrder,
  makeStepPart,
  canUndo,
  canRedo,
  onUndo,
  onRedo,
  onUpdateStep,
  onApplyConfigToSteps,
  onSaveCurrentCamera,
  onPickCustomDir,
  onExportThisStep,
}) => {
  const [activeTab, setActiveTab] = useState<SettingsTab>('content');
  const [addPartUnitId, setAddPartUnitId] = useState<string>('');
  const [showCopyDialog, setShowCopyDialog] = useState(false);
  const [copyCategories, setCopyCategories] = useState<CopyCategory[]>([
    'display',
    'camera',
    'sheet',
    'explode',
  ]);
  const [copyTargetIds, setCopyTargetIds] = useState<Set<string>>(new Set());

  const cfg: StepConfig = step.config ?? makeDefaultStepConfig(projectSettings);
  const warnings = useMemo(
    () => computeStepWarnings(step, modelDiagonal),
    [step, modelDiagonal]
  );

  const patchConfig = (patch: Partial<StepConfig>) => {
    onUpdateStep({
      ...step,
      config: { ...cfg, ...patch },
    });
  };

  const updatePart = (unitId: string, patch: Partial<StepPart>) => {
    onUpdateStep({
      ...step,
      parts: step.parts.map((p) => (p.unit_id === unitId ? { ...p, ...patch } : p)),
    });
  };

  const movePartOrder = (idx: number, delta: -1 | 1) => {
    const target = idx + delta;
    if (target < 0 || target >= step.parts.length) return;
    const nextParts = [...step.parts];
    [nextParts[idx], nextParts[target]] = [nextParts[target], nextParts[idx]];
    onUpdateStep({ ...step, parts: nextParts });
  };

  const removePartFromStep = (unitId: string) => {
    onUpdateStep({
      ...step,
      parts: step.parts.filter((p) => p.unit_id !== unitId),
    });
  };

  const stepUnitIds = useMemo(() => new Set(step.parts.map((p) => p.unit_id)), [step.parts]);
  const availableUnits = useMemo(
    () => allUnits.filter((u) => !stepUnitIds.has(u.id)),
    [allUnits, stepUnitIds]
  );

  const addPartToStep = () => {
    const u = availableUnits.find((x) => x.id === addPartUnitId) ?? availableUnits[0];
    if (!u) return;
    const sp = makeStepPart(u);
    onUpdateStep({
      ...step,
      parts: [...step.parts, sp],
    });
    setAddPartUnitId('');
  };

  const resetSection = (section: SettingsTab | 'all') => {
    const def = makeDefaultStepConfig(projectSettings);
    if (section === 'content' || section === 'all') {
      onUpdateStep({
        ...step,
        title: cfg.auto_title ?? step.title,
        notes: cfg.auto_notes ?? step.notes,
        custom_title: false,
        config: {
          ...cfg,
          custom_notes: false,
          ...(section === 'all' ? def : {}),
        },
      });
      return;
    }
    if (section === 'parts') {
      onUpdateStep({
        ...step,
        parts: step.parts.map((p) => ({
          ...p,
          custom_dir: null,
          explode_dist_ratio: null,
          move_with_parent_id: null,
          remove_dir: p.auto_remove_dir ?? p.remove_dir,
          explode_dist: p.auto_explode_dist ?? p.explode_dist,
        })),
        config: { ...cfg, explode_factor: def.explode_factor, auto_spacing: def.auto_spacing },
      });
      return;
    }
    if (section === 'display') {
      patchConfig(copyStepConfigFields(def, cfg, ['display']));
    } else if (section === 'camera') {
      patchConfig(copyStepConfigFields(def, cfg, ['camera']));
    } else if (section === 'sheet') {
      patchConfig(copyStepConfigFields(def, cfg, ['sheet']));
    }
  };

  const shortId = (step.step_id ?? 'unassigned').slice(0, 8);
  const maxPartDist = Math.max(10, Math.round(modelDiagonal * 2));

  return (
    <div
      data-testid="step-settings-panel"
      data-step-id={step.step_id ?? ''}
      className="absolute top-3 left-3 bg-white/95 backdrop-blur border border-[#0B2A4A] rounded-lg shadow-lg text-xs w-[360px] max-h-[78vh] flex flex-col z-20"
    >
      {/* Header: Step id / Step N of M */}
      <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 rounded-t-lg flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-500 flex items-center gap-1.5">
            <span title={step.step_id ?? ''}>ID {shortId}</span>
            <span>/</span>
            <span className="text-[#0B2A4A]">
              Step {stepIndex + 1} of {totalSteps}
            </span>
          </div>
          <div className="font-bold text-xs text-[#0B2A4A] truncate">{step.title}</div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            onClick={onUndo}
            disabled={!canUndo}
            className="p-1 rounded border border-slate-200 bg-white hover:bg-slate-100 disabled:opacity-35"
            title="Undo step edit"
          >
            <Undo2 size={12} />
          </button>
          <button
            onClick={onRedo}
            disabled={!canRedo}
            className="p-1 rounded border border-slate-200 bg-white hover:bg-slate-100 disabled:opacity-35"
            title="Redo step edit"
          >
            <Redo2 size={12} />
          </button>
          {onExportThisStep && step.step_id && (
            <button
              onClick={() => onExportThisStep(step.step_id!)}
              className="px-2 py-1 rounded bg-[#1657B4] text-white font-semibold text-[11px] flex items-center gap-1 hover:bg-[#124591]"
              title="Export this step to PDF"
            >
              <FileDown size={12} />
              Export
            </button>
          )}
        </div>
      </div>

      {/* Non-blocking warnings */}
      {warnings.length > 0 && (
        <div className="px-3 py-1.5 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-900 space-y-0.5">
          {warnings.map((w) => (
            <div key={w.code} className="flex items-center gap-1.5">
              <AlertTriangle size={12} className="shrink-0 text-amber-600" />
              <span>{w.message}</span>
            </div>
          ))}
        </div>
      )}

      {/* Sub-tabs */}
      <div className="flex border-b border-slate-200 bg-white text-[11px] font-semibold">
        {(
          [
            ['content', 'Content'],
            ['parts', 'Parts & Explode'],
            ['display', 'Display'],
            ['camera', 'Camera'],
            ['sheet', 'Sheet'],
            ['why', 'Why'],
          ] as [SettingsTab, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            onClick={() => setActiveTab(id)}
            className={`flex-1 py-1.5 border-b-2 transition-colors ${
              activeTab === id
                ? 'border-[#1657B4] text-[#0B2A4A] bg-blue-50/40'
                : 'border-transparent text-slate-500 hover:text-[#0B2A4A]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Body */}
      <div className="p-3 overflow-y-auto space-y-3 flex-1">
        {activeTab === 'content' && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase text-slate-500">
                Title &amp; Notes
              </span>
              <button
                onClick={() => resetSection('content')}
                className="text-[10px] text-[#1657B4] hover:underline flex items-center gap-0.5"
              >
                <RotateCcw size={10} /> Reset to automatic
              </button>
            </div>

            <div>
              <div className="flex items-center justify-between mb-0.5">
                <label className="text-[11px] font-semibold text-slate-700">Title</label>
                <span
                  className={`px-1.5 py-0.2 rounded text-[9px] font-bold ${
                    step.custom_title
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {step.custom_title ? 'Edited' : 'Auto'}
                </span>
              </div>
              <input
                type="text"
                value={step.title}
                onChange={(e) =>
                  onUpdateStep({ ...step, title: e.target.value, custom_title: true })
                }
                aria-label="Step title"
                className="w-full px-2 py-1 text-xs font-bold text-[#0B2A4A] border border-slate-300 rounded focus:outline-none focus:border-[#3F7CCB]"
              />
            </div>

            <div>
              <div className="flex items-center justify-between mb-0.5">
                <label className="text-[11px] font-semibold text-slate-700">Notes</label>
                <span
                  className={`px-1.5 py-0.2 rounded text-[9px] font-bold ${
                    cfg.custom_notes
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {cfg.custom_notes ? 'Edited' : 'Auto'}
                </span>
              </div>
              <textarea
                rows={3}
                value={step.notes}
                onChange={(e) =>
                  onUpdateStep({
                    ...step,
                    notes: e.target.value,
                    config: { ...cfg, custom_notes: true },
                  })
                }
                aria-label="Step notes"
                className="w-full px-2 py-1 text-[11px] text-slate-700 border border-slate-300 rounded focus:outline-none focus:border-[#3F7CCB]"
              />
            </div>

            <div>
              <div className="text-[10px] font-bold uppercase text-slate-500 mb-1">
                Part Order in Step ({step.parts.length})
              </div>
              <div className="space-y-1 max-h-40 overflow-y-auto">
                {step.parts.map((p, idx) => (
                  <div
                    key={p.unit_id}
                    className="flex items-center justify-between px-2 py-1 bg-slate-50 border border-slate-200 rounded"
                  >
                    <span className="font-semibold text-[#0B2A4A] truncate">
                      {idx + 1}. {p.part_no}
                    </span>
                    <div className="flex items-center gap-0.5">
                      <button
                        onClick={() => movePartOrder(idx, -1)}
                        disabled={idx === 0}
                        className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                        title="Move part up"
                      >
                        <ArrowUp size={11} />
                      </button>
                      <button
                        onClick={() => movePartOrder(idx, 1)}
                        disabled={idx === step.parts.length - 1}
                        className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                        title="Move part down"
                      >
                        <ArrowDown size={11} />
                      </button>
                      <button
                        onClick={() => removePartFromStep(p.unit_id)}
                        className="p-0.5 rounded hover:bg-red-100 text-red-600"
                        title="Remove part from step"
                      >
                        <Trash2 size={11} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              {availableUnits.length > 0 && (
                <div className="flex items-center gap-1 mt-1.5">
                  <select
                    value={addPartUnitId || availableUnits[0]?.id || ''}
                    onChange={(e) => setAddPartUnitId(e.target.value)}
                    className="flex-1 px-1.5 py-1 border border-slate-300 rounded text-[11px] bg-white"
                  >
                    {availableUnits.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.part_no} ({u.step_name})
                      </option>
                    ))}
                  </select>
                  <button
                    onClick={addPartToStep}
                    className="px-2 py-1 rounded bg-[#0B2A4A] text-white text-[11px] font-semibold flex items-center gap-0.5"
                  >
                    <Plus size={11} /> Add
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === 'parts' && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase text-slate-500">
                Exploded View &amp; Per-Part Travel
              </span>
              <button
                onClick={() => resetSection('parts')}
                className="text-[10px] text-[#1657B4] hover:underline flex items-center gap-0.5"
              >
                <RotateCcw size={10} /> Reset to automatic
              </button>
            </div>

            <div className="p-2 bg-slate-50 border border-slate-200 rounded space-y-1.5">
              <label className="flex items-center justify-between text-[11px]">
                <span className="font-semibold">Explode factor</span>
                <span>{cfg.explode_factor.toFixed(2)}x</span>
              </label>
              <input
                type="range"
                min={0}
                max={2}
                step={0.05}
                value={cfg.explode_factor}
                onChange={(e) => patchConfig({ explode_factor: parseFloat(e.target.value) })}
                className="w-full accent-[#E4572E]"
              />
              <label className="flex items-center justify-between text-[11px] pt-1">
                <span>Auto-spacing (avoid overlaps)</span>
                <input
                  type="checkbox"
                  checked={cfg.auto_spacing}
                  onChange={(e) => patchConfig({ auto_spacing: e.target.checked })}
                />
              </label>
            </div>

            <div className="space-y-1.5">
              {step.parts.map((p) => {
                const effDir = getEffectivePartDirection(p);
                const effDist = getEffectivePartDistance(p, modelDiagonal, 1.0);
                const otherParts = step.parts.filter((op) => op.unit_id !== p.unit_id);
                return (
                  <div
                    key={p.unit_id}
                    className="p-2 rounded bg-slate-50 border border-slate-200 space-y-1.5"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-[#0B2A4A]">{p.part_no}</span>
                      <div className="flex items-center gap-1">
                        <input
                          type="number"
                          min={0}
                          max={maxPartDist}
                          step={Math.max(1, Math.round(modelDiagonal * 0.01))}
                          value={Math.round(effDist)}
                          onChange={(e) => {
                            const val = Math.max(0, parseFloat(e.target.value) || 0);
                            updatePart(p.unit_id, {
                              explode_dist: val,
                              explode_dist_ratio: val / modelDiagonal,
                            });
                          }}
                          className="w-16 px-1 py-0.5 text-right border border-slate-300 rounded text-[11px] bg-white"
                          aria-label={`Distance for ${p.part_no}`}
                        />
                        <span className="text-[10px] text-slate-500">
                          {projectSettings?.units ?? 'mm'}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center gap-1 flex-wrap">
                      {AXES.map((ax) => {
                        const isSel =
                          Math.abs(effDir[0] - ax.vec[0]) < 0.05 &&
                          Math.abs(effDir[1] - ax.vec[1]) < 0.05 &&
                          Math.abs(effDir[2] - ax.vec[2]) < 0.05;
                        return (
                          <button
                            key={ax.label}
                            onClick={() =>
                              updatePart(p.unit_id, {
                                remove_dir: ax.vec,
                                custom_dir: ax.vec,
                              })
                            }
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
                              isSel
                                ? 'bg-[#1657B4] text-white border-[#1657B4]'
                                : 'bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white'
                            }`}
                          >
                            {ax.label}
                          </button>
                        );
                      })}
                      {onPickCustomDir && (
                        <button
                          onClick={() => onPickCustomDir(p.unit_id)}
                          className="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-white border border-slate-300 hover:bg-slate-100"
                          title="Use current camera view vector as custom direction"
                        >
                          Custom
                        </button>
                      )}
                    </div>

                    <input
                      type="range"
                      min={0}
                      max={maxPartDist}
                      step={Math.max(1, Math.round(modelDiagonal * 0.01))}
                      value={effDist}
                      onChange={(e) => {
                        const val = parseFloat(e.target.value);
                        updatePart(p.unit_id, {
                          explode_dist: val,
                          explode_dist_ratio: val / modelDiagonal,
                        });
                      }}
                      className="w-full accent-[#E4572E]"
                    />

                    {otherParts.length > 0 && (
                      <label className="flex items-center justify-between text-[10px] text-slate-600">
                        <span>Move with parent</span>
                        <select
                          value={p.move_with_parent_id ?? ''}
                          onChange={(e) =>
                            updatePart(p.unit_id, {
                              move_with_parent_id: e.target.value || null,
                            })
                          }
                          className="px-1.5 py-0.5 border border-slate-300 rounded bg-white text-[10px]"
                        >
                          <option value="">None (independent)</option>
                          {otherParts.map((op) => (
                            <option key={op.unit_id} value={op.unit_id}>
                              {op.part_no}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {activeTab === 'display' && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase text-slate-500">
                Display Options
              </span>
              <button
                onClick={() => resetSection('display')}
                className="text-[10px] text-[#1657B4] hover:underline flex items-center gap-0.5"
              >
                <RotateCcw size={10} /> Reset to automatic
              </button>
            </div>

            <label className="flex items-center justify-between">
              <span>Previous parts</span>
              <select
                value={cfg.previous_parts_mode}
                onChange={(e) =>
                  patchConfig({
                    previous_parts_mode: e.target.value as StepConfig['previous_parts_mode'],
                  })
                }
                aria-label="Previous parts display"
                className="px-2 py-1 border border-slate-300 rounded bg-white"
              >
                <option value="grey">Grey</option>
                <option value="transparent">Transparent</option>
                <option value="hidden">Hidden</option>
              </select>
            </label>

            <label className="flex items-center justify-between">
              <span>Base part always visible</span>
              <input
                type="checkbox"
                checked={cfg.base_part_always_visible}
                onChange={(e) => patchConfig({ base_part_always_visible: e.target.checked })}
              />
            </label>

            <label className="flex items-center justify-between">
              <span>New parts colour</span>
              <input
                type="color"
                value={cfg.new_parts_color}
                onChange={(e) => patchConfig({ new_parts_color: e.target.value })}
                className="w-8 h-6 border border-slate-300 rounded cursor-pointer"
              />
            </label>

            <label className="flex items-center justify-between">
              <span>Show arrows</span>
              <input
                type="checkbox"
                checked={cfg.show_arrows}
                onChange={(e) => patchConfig({ show_arrows: e.target.checked })}
              />
            </label>

            <label className="flex items-center justify-between">
              <span>Show labels</span>
              <input
                type="checkbox"
                checked={cfg.show_labels}
                onChange={(e) => patchConfig({ show_labels: e.target.checked })}
              />
            </label>

            <label className="flex items-center justify-between">
              <span>Label style</span>
              <select
                value={cfg.label_style}
                onChange={(e) =>
                  patchConfig({ label_style: e.target.value as StepConfig['label_style'] })
                }
                className="px-2 py-1 border border-slate-300 rounded bg-white"
              >
                <option value="pill">Pill</option>
                <option value="callout">Callout</option>
                <option value="minimal">Minimal</option>
              </select>
            </label>

            <label className="flex items-center justify-between">
              <span>Edge lines</span>
              <input
                type="checkbox"
                checked={cfg.show_edges}
                onChange={(e) => patchConfig({ show_edges: e.target.checked })}
              />
            </label>
          </div>
        )}

        {activeTab === 'camera' && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase text-slate-500">
                Camera &amp; Framing
              </span>
              <button
                onClick={() => resetSection('camera')}
                className="text-[10px] text-[#1657B4] hover:underline flex items-center gap-0.5"
              >
                <RotateCcw size={10} /> Reset to automatic
              </button>
            </div>

            <label className="flex items-center justify-between">
              <span>Isometric quadrant</span>
              <select
                value={cfg.quadrant}
                onChange={(e) =>
                  patchConfig({ quadrant: e.target.value as StepConfig['quadrant'] })
                }
                aria-label="Isometric quadrant"
                className="px-2 py-1 border border-slate-300 rounded bg-white"
              >
                <option value="iso_ne">Iso NE (+X +Y +Z)</option>
                <option value="iso_nw">Iso NW (-X +Y +Z)</option>
                <option value="iso_se">Iso SE (+X +Y -Z)</option>
                <option value="iso_sw">Iso SW (-X +Y -Z)</option>
                <option value="custom">Custom orbit</option>
              </select>
            </label>

            <label className="flex items-center justify-between">
              <span>Lock camera across steps</span>
              <input
                type="checkbox"
                checked={cfg.lock_camera}
                onChange={(e) => patchConfig({ lock_camera: e.target.checked })}
              />
            </label>

            <label className="flex items-center justify-between">
              <span>Auto-fit to exploded bounds</span>
              <input
                type="checkbox"
                checked={cfg.auto_fit_bounds}
                onChange={(e) => patchConfig({ auto_fit_bounds: e.target.checked })}
              />
            </label>

            {onSaveCurrentCamera && (
              <button
                onClick={onSaveCurrentCamera}
                className="w-full py-1.5 rounded bg-[#0B2A4A] text-white font-semibold flex items-center justify-center gap-1.5 hover:bg-[#143d68]"
              >
                <Camera size={12} /> Save current view for this step
              </button>
            )}
            {cfg.camera_state && (
              <div className="text-[10px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded px-2 py-1">
                Saved view: [{cfg.camera_state.position.map((v) => Math.round(v)).join(', ')}]
              </div>
            )}
          </div>
        )}

        {activeTab === 'sheet' && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase text-slate-500">
                Sheet Layout &amp; Content
              </span>
              <button
                onClick={() => resetSection('sheet')}
                className="text-[10px] text-[#1657B4] hover:underline flex items-center gap-0.5"
              >
                <RotateCcw size={10} /> Reset to automatic
              </button>
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              <label className="flex items-center justify-between p-1.5 bg-slate-50 rounded border border-slate-200">
                <span>Parts table</span>
                <input
                  type="checkbox"
                  checked={cfg.show_parts_table}
                  onChange={(e) => patchConfig({ show_parts_table: e.target.checked })}
                />
              </label>
              <label className="flex items-center justify-between p-1.5 bg-slate-50 rounded border border-slate-200">
                <span>Notes</span>
                <input
                  type="checkbox"
                  checked={cfg.show_notes}
                  onChange={(e) => patchConfig({ show_notes: e.target.checked })}
                />
              </label>
              <label className="flex items-center justify-between p-1.5 bg-slate-50 rounded border border-slate-200">
                <span>Legend</span>
                <input
                  type="checkbox"
                  checked={cfg.show_legend}
                  onChange={(e) => patchConfig({ show_legend: e.target.checked })}
                />
              </label>
              <label className="flex items-center justify-between p-1.5 bg-slate-50 rounded border border-slate-200">
                <span>Title block</span>
                <input
                  type="checkbox"
                  checked={cfg.show_title_block}
                  onChange={(e) => patchConfig({ show_title_block: e.target.checked })}
                />
              </label>
            </div>

            <label className="flex items-center justify-between">
              <span>Stamp</span>
              <select
                value={cfg.stamp}
                onChange={(e) => patchConfig({ stamp: e.target.value as StepConfig['stamp'] })}
                className="px-2 py-1 border border-slate-300 rounded bg-white"
              >
                <option value="PRELIMINARY">PRELIMINARY</option>
                <option value="DRAFT">DRAFT</option>
                <option value="none">None</option>
              </select>
            </label>

            <div>
              <div className="text-[11px] font-semibold text-slate-700 mb-1">Table columns</div>
              <div className="flex flex-wrap gap-1">
                {[
                  ['part_no', 'Part No.'],
                  ['qty', 'Qty'],
                  ['step_name', 'STEP name'],
                  ['node_type', 'Type'],
                ].map(([colId, colLabel]) => {
                  const active = cfg.table_columns.includes(colId);
                  return (
                    <button
                      key={colId}
                      onClick={() => {
                        const next = active
                          ? cfg.table_columns.filter((c) => c !== colId)
                          : [...cfg.table_columns, colId];
                        if (next.length > 0) patchConfig({ table_columns: next });
                      }}
                      className={`px-2 py-0.5 rounded border text-[10px] font-semibold ${
                        active
                          ? 'bg-[#1657B4] text-white border-[#1657B4]'
                          : 'bg-white text-slate-600 border-slate-300'
                      }`}
                    >
                      {colLabel}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <label className="flex flex-col gap-0.5">
                <span>Paper size</span>
                <select
                  value={cfg.paper_size}
                  onChange={(e) =>
                    patchConfig({ paper_size: e.target.value as 'A3' | 'A4' })
                  }
                  className="px-2 py-1 border border-slate-300 rounded bg-white"
                >
                  <option value="A3">A3</option>
                  <option value="A4">A4</option>
                </select>
              </label>
              <label className="flex flex-col gap-0.5">
                <span>Orientation</span>
                <select
                  value={cfg.orientation}
                  onChange={(e) =>
                    patchConfig({ orientation: e.target.value as 'landscape' | 'portrait' })
                  }
                  className="px-2 py-1 border border-slate-300 rounded bg-white"
                >
                  <option value="landscape">Landscape</option>
                  <option value="portrait">Portrait</option>
                </select>
              </label>
            </div>

            <label className="flex items-center justify-between">
              <span>3D view zoom ({Math.round(cfg.view_zoom * 100)}%)</span>
              <input
                type="range"
                min={0.5}
                max={2}
                step={0.05}
                value={cfg.view_zoom}
                onChange={(e) => patchConfig({ view_zoom: parseFloat(e.target.value) })}
                className="w-32 accent-[#1657B4]"
              />
            </label>

            <label className="flex items-center justify-between">
              <span>Sheet numbering</span>
              <select
                value={cfg.sheet_numbering}
                onChange={(e) =>
                  patchConfig({
                    sheet_numbering: e.target.value as StepConfig['sheet_numbering'],
                  })
                }
                className="px-2 py-1 border border-slate-300 rounded bg-white"
              >
                <option value="sequence">Position in sequence</option>
                <option value="standalone">Standalone (1 OF 1)</option>
              </select>
            </label>
          </div>
        )}

        {activeTab === 'why' && (
          <div data-testid="why-order-panel" className="space-y-2">
            <div className="text-[10px] font-bold uppercase text-slate-500">
              Why This Step Order ({step.parts.length} parts)
            </div>
            {step.parts.map((p) => {
              const info = whyOrder?.by_unit_id?.[p.unit_id];
              return (
                <div
                  key={p.unit_id}
                  className={`p-2 rounded border text-[11px] space-y-0.5 ${
                    info?.violation
                      ? 'bg-amber-50 border-amber-300'
                      : 'bg-slate-50 border-slate-200'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-[#0B2A4A]">{p.part_no}</span>
                    <span className="text-[10px] px-1.5 py-0.2 rounded bg-white border border-slate-300">
                      {info?.role ?? p.node_type}
                    </span>
                  </div>
                  <div className="text-slate-600">
                    <strong>Holders:</strong>{' '}
                    {info?.holders?.length ? info.holders.join(', ') : 'Base / None'}
                  </div>
                  <div className="text-slate-600">
                    <strong>Rule:</strong> {info?.rule ?? 'Constructive dependency order'}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Footer: Copy settings / Apply to all */}
      <div className="px-3 py-2 border-t border-slate-200 bg-slate-50 rounded-b-lg flex items-center justify-between gap-2">
        <button
          onClick={() => {
            setCopyTargetIds(
              new Set(allSteps.filter((s) => s.step_id && s.step_id !== step.step_id).map((s) => s.step_id!))
            );
            setShowCopyDialog((v) => !v);
          }}
          className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-semibold flex items-center gap-1"
        >
          <Copy size={11} /> Copy settings...
        </button>
        <button
          onClick={() => {
            const others = allSteps
              .filter((s) => s.step_id && s.step_id !== step.step_id)
              .map((s) => s.step_id!);
            onApplyConfigToSteps(others, ['display', 'camera', 'sheet', 'explode']);
          }}
          className="px-2 py-1 rounded bg-[#0B2A4A] text-white hover:bg-[#133b66] text-[11px] font-semibold"
        >
          Apply to all steps
        </button>
      </div>

      {showCopyDialog && (
        <div className="p-3 border-t border-slate-200 bg-blue-50/70 space-y-2">
          <div className="font-bold text-[11px] text-[#0B2A4A]">Copy settings to other steps</div>
          <div className="flex flex-wrap gap-1.5 text-[10px]">
            {(['display', 'camera', 'sheet', 'explode'] as CopyCategory[]).map((cat) => (
              <label key={cat} className="flex items-center gap-1 bg-white px-1.5 py-0.5 rounded border">
                <input
                  type="checkbox"
                  checked={copyCategories.includes(cat)}
                  onChange={(e) =>
                    setCopyCategories((prev) =>
                      e.target.checked ? [...prev, cat] : prev.filter((c) => c !== cat)
                    )
                  }
                />
                <span className="capitalize">{cat}</span>
              </label>
            ))}
          </div>
          <div className="max-h-24 overflow-y-auto space-y-0.5 text-[10px]">
            {allSteps
              .filter((s) => s.step_id && s.step_id !== step.step_id)
              .map((s, idx) => (
                <label key={s.step_id} className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={copyTargetIds.has(s.step_id!)}
                    onChange={(e) => {
                      const next = new Set(copyTargetIds);
                      if (e.target.checked) next.add(s.step_id!);
                      else next.delete(s.step_id!);
                      setCopyTargetIds(next);
                    }}
                  />
                  <span className="truncate">
                    S{idx + 1}: {s.title}
                  </span>
                </label>
              ))}
          </div>
          <div className="flex justify-end gap-1.5">
            <button
              onClick={() => setShowCopyDialog(false)}
              className="px-2 py-0.5 rounded border bg-white text-[10px]"
            >
              Cancel
            </button>
            <button
              onClick={() => {
                onApplyConfigToSteps(Array.from(copyTargetIds), copyCategories);
                setShowCopyDialog(false);
              }}
              className="px-2 py-0.5 rounded bg-[#1657B4] text-white text-[10px] font-semibold"
            >
              Copy selected
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
