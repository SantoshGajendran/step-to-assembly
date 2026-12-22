import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Camera, ChevronDown, ChevronUp, Lock, Wrench } from 'lucide-react';
import type { AssemblyStep, StepCamera, StepPart, UnitChoice } from '../../types';
import { formatDim } from '../../utils/units';
import { PartIcon } from '../PartIcon';
import { Badge, Button, Input } from '../ui';
import { EXPLODE_AXES } from './constants';

export interface ActiveStepInspectorProps {
  step: AssemblyStep;
  modelDiagMm: number;
  units: UnitChoice;
  defaultPartByUnitId?: Map<string, StepPart>;
  selectedGizmoUnitId?: string | null;
  gizmoCollisionFree?: boolean | null;
  gizmoBlockingParts?: string[];
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onSelectPart?: (unitOrLeafId: string | null) => void;
  onSelectGizmoUnit?: (unitId: string | null) => void;
  onCaptureCamera?: () => StepCamera | null;
  onUpdateStep: (updated: AssemblyStep) => void;
  onApplyIdenticalAllSteps?: (
    templates: Record<string, { remove_dir: [number, number, number]; explode_dist: number }>
  ) => void;
  docked?: boolean;
}

export const ActiveStepInspector: React.FC<ActiveStepInspectorProps> = ({
  step,
  modelDiagMm,
  units,
  defaultPartByUnitId,
  selectedGizmoUnitId,
  gizmoCollisionFree = null,
  gizmoBlockingParts = [],
  locateUnitId,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onSelectPart,
  onSelectGizmoUnit,
  onCaptureCamera,
  onUpdateStep,
  onApplyIdenticalAllSteps,
  docked = false,
}) => {
  const [showShopMeta, setShowShopMeta] = useState(
    Boolean(
      (step.tools_required && step.tools_required.length > 0) ||
        step.torque_spec ||
        step.safety_warning ||
        step.estimated_minutes
    )
  );
  const [minimized, setMinimized] = useState(false);
  const [expandedPartId, setExpandedPartId] = useState<string | null>(step.parts[0]?.unit_id ?? null);
  const [selectedPartIds, setSelectedPartIds] = useState<Set<string>>(new Set());
  const [bulkDistance, setBulkDistance] = useState<number | null>(null);
  const [customVecByUnit, setCustomVecByUnit] = useState<Record<string, string>>({});
  const partRowRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    setExpandedPartId(step.parts[0]?.unit_id ?? null);
    setSelectedPartIds(new Set());
    setBulkDistance(null);
    setCustomVecByUnit({});
  }, [step.step_number]);

  useEffect(() => {
    if (!locateUnitId && (!locatedLeafIds || locatedLeafIds.size === 0)) return;
    const match = step.parts.find(
      (p) =>
        (locateUnitId && p.unit_id === locateUnitId) ||
        p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
    );
    if (match) {
      setMinimized(false);
      setExpandedPartId(match.unit_id);
      const rowEl = partRowRefs.current[match.unit_id];
      if (rowEl) {
        requestAnimationFrame(() => rowEl.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
      }
    }
  }, [locateUnitId, locatedLeafIds, step.parts]);

  const isLocked = Boolean(step.locked);
  const updatePart = (unitId: string, patch: Partial<StepPart>, overrideFlag = true) => {
    if (isLocked) return;
    const revokesManual = patch.remove_dir !== undefined;
    onUpdateStep({
      ...step,
      source: 'manual',
      parts: step.parts.map((p) =>
        p.unit_id === unitId
          ? {
              ...p,
              ...patch,
              explode_override: overrideFlag,
              collision_checked: false,
              ...(revokesManual ? { manual_insertion: false, manual_fingerprint: null } : {}),
            }
          : p
      ),
    });
  };

  const maxDist = Math.max(400, Math.round(modelDiagMm * 1.2));
  const stepDist = Math.max(5, Math.round(maxDist / 60));
  const selectedParts = step.parts.filter((part) => selectedPartIds.has(part.unit_id));

  const updateSelectedParts = (
    getPatch: (part: StepPart) => Partial<StepPart>,
    includeIdentical = false
  ) => {
    if (isLocked || selectedParts.length === 0) return;
    const selectedByPartNo = new Map<string, StepPart>();
    for (const part of selectedParts) {
      if (!selectedByPartNo.has(part.part_no)) selectedByPartNo.set(part.part_no, part);
    }
    onUpdateStep({
      ...step,
      source: 'manual',
      parts: step.parts.map((part) => {
        const source = selectedPartIds.has(part.unit_id)
          ? part
          : includeIdentical
            ? selectedByPartNo.get(part.part_no)
            : undefined;
        if (!source) return part;
        const patch = getPatch(source);
        const revokesManual = patch.remove_dir !== undefined;
        return {
          ...part,
          ...patch,
          explode_override: true,
          collision_checked: false,
          ...(revokesManual ? { manual_insertion: false, manual_fingerprint: null } : {}),
        };
      }),
    });
  };

  return (
    <div
      className={
        docked
          ? 'active-step-inspector w-72 border-l border-slate-200 bg-white p-2.5 text-xs overflow-auto shrink-0 h-full'
          : 'absolute top-3 left-3 bg-white/95 backdrop-blur border border-slate-200 rounded-xl p-2.5 shadow-lg text-xs w-72 max-h-[68vh] overflow-auto'
      }
    >
      <div className="flex items-center justify-between mb-1.5 gap-1">
        <button
          type="button"
          onClick={() => setMinimized((m) => !m)}
          className="flex items-center gap-1 font-bold text-[11px] text-[var(--color-brand)] hover:text-[var(--color-accent)] cursor-pointer"
        >
          {minimized ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
          Step {step.step_number} details
        </button>
        <div className="flex items-center gap-1">
          {onCaptureCamera && (
            <button
              type="button"
              disabled={isLocked}
              onClick={() => {
                if (isLocked) return;
                if (step.camera) {
                  onUpdateStep({ ...step, camera: null });
                } else {
                  const cam = onCaptureCamera();
                  if (cam) onUpdateStep({ ...step, camera: cam });
                }
              }}
              className={`px-1.5 py-0.5 rounded text-[10px] font-semibold flex items-center gap-0.5 border cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
                step.camera
                  ? 'bg-[var(--color-success-soft)] border-[var(--color-success-border)] text-[var(--color-success-text)]'
                  : 'bg-[var(--color-surface)] border-[var(--color-border-strong)] text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)]'
              }`}
              title={
                isLocked
                  ? 'Unlock step to edit view'
                  : step.camera
                    ? 'Remove saved view'
                    : 'Save current 3D view'
              }
            >
              <Camera size={10} />
              {step.camera ? 'Saved' : 'Save view'}
            </button>
          )}
          {isLocked && (
            <Badge tone="warning" title="Step is locked; unlock to edit">
              <Lock size={9} />
              Locked
            </Badge>
          )}
          {step.source && (
            <Badge tone="neutral" className="uppercase text-[10px]">
              {step.source}
            </Badge>
          )}
        </div>
      </div>

      {!minimized && (
        <>
          <input
            type="text"
            value={step.title}
            disabled={isLocked}
            onChange={(e) => onUpdateStep({ ...step, source: 'manual', title: e.target.value })}
            aria-label="Step title"
            className="w-full px-2 py-1 text-xs font-bold text-[#0B2A4A] border border-slate-200 rounded-md mb-1.5 focus:outline-none focus:border-[#3F7CCB] disabled:bg-slate-100 disabled:text-slate-500"
          />
          <div className="flex items-center justify-between gap-1 mb-1">
            <span className="text-[10px] font-semibold text-[var(--color-text-muted)]">
              Work instruction
            </span>
            <Button
              variant="secondary"
              size="sm"
              disabled={isLocked || step.parts.length === 0}
              onClick={() => {
                if (isLocked || step.parts.length === 0) return;
                const humanDir = (v: number[]) => {
                  if (!v || v.length !== 3) return '';
                  const ax = [0, 1, 2].reduce((best, i) => (Math.abs(v[i]) > Math.abs(v[best]) ? i : best), 0);
                  if (Math.abs(v[ax]) < 0.7) {
                    return `angled (${v.map((n) => (n >= 0 ? `+${n.toFixed(2)}` : n.toFixed(2))).join(', ')})`;
                  }
                  const key = `${ax}:${v[ax] >= 0 ? 1 : -1}`;
                  const map: Record<string, string> = {
                    '0:1': 'from the right (+X)',
                    '0:-1': 'from the left (-X)',
                    '1:1': 'from the top (+Y)',
                    '1:-1': 'from the bottom (-Y)',
                    '2:1': 'from the front (+Z)',
                    '2:-1': 'from the rear (-Z)',
                  };
                  return map[key] ?? '';
                };
                const opKind = step.operation || 'place';
                const verb =
                  opKind === 'fasten'
                    ? 'Fasten'
                    : opKind === 'torque'
                    ? 'Torque'
                    : opKind === 'close'
                    ? 'Close & latch'
                    : 'Place';
                const seatPhrase =
                  opKind === 'fasten' || opKind === 'torque'
                    ? 'tight without cross-threading.'
                    : 'until flush.';
                const counts = new Map<
                  string,
                  { partNo: string; dir: string; dist: number; role: string; isSub: boolean; qty: number; manual: boolean }
                >();
                for (const p of step.parts) {
                  const dir = humanDir(p.remove_dir);
                  const role = (p.role || '').trim();
                  const dist = Math.round(p.explode_dist || 0);
                  const k = `${p.part_no}|${dir}|${role}`;
                  const cur = counts.get(k);
                  if (cur) {
                    cur.qty += 1;
                    cur.manual = cur.manual || Boolean(p.manual_insertion);
                  } else {
                    counts.set(k, {
                      partNo: p.part_no,
                      dir,
                      dist,
                      role,
                      isSub: p.node_type === 'subassembly',
                      qty: 1,
                      manual: Boolean(p.manual_insertion),
                    });
                  }
                }
                const lines: string[] = [];
                let i = 1;
                for (const item of counts.values()) {
                  const q = item.qty > 1 ? `${item.qty}× ` : '';
                  const typeLbl = item.isSub ? ' sub-assembly' : '';
                  const roleLbl = item.role ? ` (${item.role})` : '';
                  const moveTxt =
                    item.dir && item.dist > 0
                      ? ` ${item.dir}, slide in ${item.dist} mm ${seatPhrase}`
                      : item.dir
                      ? ` ${item.dir}, seat ${seatPhrase}`
                      : `, seat ${seatPhrase}`;
                  const manualNote = item.manual ? ' [Manual fit]' : '';
                  lines.push(`${i}. ${verb} ${q}${item.partNo}${typeLbl}${roleLbl}${moveTxt}${manualNote}`);
                  i += 1;
                }
                if (step.requires_loose_fit) {
                  lines.push('Keep fasteners loose until alignment is confirmed.');
                }
                if (step.gate_check) {
                  lines.push(`Check: ${step.gate_check}. Verify flush fit with no visible gap.`);
                } else {
                  lines.push('Check: Verify all parts are seated flush with no visible gap.');
                }
                if (step.safety_warning) {
                  lines.push(`SAFETY: ${step.safety_warning}`);
                }
                if (step.parts.some((p) => p.collision_free === false && !p.manual_insertion)) {
                  lines.push('WARNING: Clearance interlock flagged — verify path in 3D before assembly.');
                }
                onUpdateStep({ ...step, source: 'manual', notes: lines.join('\n') });
              }}
              className="!h-auto !px-1.5 !py-0.5 !text-[10px]"
              title="Auto-draft numbered operator instructions from this step's parts, directions, tools, and checks"
            >
              Auto-write
            </Button>
          </div>
          <textarea
            rows={7}
            value={step.notes}
            disabled={isLocked}
            onChange={(e) => onUpdateStep({ ...step, source: 'manual', notes: e.target.value })}
            aria-label="Step notes"
            className="w-full px-2 py-1 text-[11px] text-slate-700 border border-slate-200 rounded-md mb-1.5 focus:outline-none focus:border-[#3F7CCB] disabled:bg-slate-100 disabled:text-slate-500 leading-snug"
          />

          <div className="mb-2 border border-slate-200 rounded-md bg-slate-50/70 px-2 py-1">
            <button
              type="button"
              onClick={() => setShowShopMeta((v) => !v)}
              className="w-full flex items-center justify-between text-[10px] font-semibold text-[var(--color-brand)] cursor-pointer"
            >
              <span className="flex items-center gap-1">
                <Wrench size={10} />
                Tools &amp; safety
              </span>
              <span>{showShopMeta ? 'Hide' : 'Edit'}</span>
            </button>
            {showShopMeta && (
              <div className="mt-1.5 space-y-1 text-[10px]">
                <input
                  type="text"
                  disabled={isLocked}
                  placeholder="Tools (comma-separated, e.g. 10mm socket, Hex 4)"
                  aria-label="Required tools"
                  value={(step.tools_required ?? []).join(', ')}
                  onChange={(e) =>
                    onUpdateStep({
                      ...step,
                      source: 'manual',
                      tools_required: e.target.value
                        .split(',')
                        .map((t) => t.trim())
                        .filter(Boolean),
                    })
                  }
                  className="w-full px-1.5 py-0.5 border border-slate-300 rounded bg-white disabled:bg-slate-100"
                />
                <div className="grid grid-cols-2 gap-1">
                  <input
                    type="text"
                    disabled={isLocked}
                    placeholder="Torque (e.g. 12 Nm)"
                    aria-label="Torque specification"
                    value={step.torque_spec ?? ''}
                    onChange={(e) => onUpdateStep({ ...step, source: 'manual', torque_spec: e.target.value || null })}
                    className="px-1.5 py-0.5 border border-slate-300 rounded bg-white disabled:bg-slate-100"
                  />
                  <input
                    type="number"
                    disabled={isLocked}
                    min={1}
                    placeholder="Est. mins"
                    aria-label="Estimated minutes"
                    value={step.estimated_minutes ?? ''}
                    onChange={(e) => {
                      const n = parseInt(e.target.value, 10);
                      onUpdateStep({
                        ...step,
                        source: 'manual',
                        estimated_minutes: Number.isNaN(n) ? null : Math.max(1, n),
                      });
                    }}
                    className="px-1.5 py-0.5 border border-slate-300 rounded bg-white disabled:bg-slate-100"
                  />
                </div>
                <input
                  type="text"
                  disabled={isLocked}
                  placeholder="Safety warning (optional)"
                  aria-label="Safety warning"
                  value={step.safety_warning ?? ''}
                  onChange={(e) =>
                    onUpdateStep({ ...step, source: 'manual', safety_warning: e.target.value || null })
                  }
                  className="w-full px-1.5 py-0.5 border border-red-200 rounded bg-white disabled:bg-slate-100"
                />
              </div>
            )}
          </div>

          <div className="font-bold text-[10px] uppercase text-[var(--color-text-subtle)] mb-1">
            Parts ({step.parts.length})
          </div>
          {selectedParts.length > 0 && !isLocked && (
            <div className="mb-1.5 p-1.5 rounded border border-blue-200 bg-blue-50/70 space-y-1">
              <div className="flex items-center justify-between gap-1">
                <span className="text-[10px] font-semibold text-[#0B2A4A]">
                  Bulk edit ({selectedParts.length})
                </span>
                <button
                  type="button"
                  onClick={() => setSelectedPartIds(new Set())}
                  className="text-[10px] text-slate-600 underline"
                >
                  Clear
                </button>
              </div>
              <div className="flex items-center gap-1 flex-wrap">
                {EXPLODE_AXES.map((axis) => (
                  <button
                    key={`bulk-${axis.label}`}
                    type="button"
                    onClick={() => updateSelectedParts(() => ({ remove_dir: axis.vec }))}
                    className="px-1.5 py-0.5 rounded text-[10px] font-semibold border bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white"
                  >
                    {axis.label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() =>
                    updateSelectedParts((part) => ({
                      remove_dir: [-part.remove_dir[0], -part.remove_dir[1], -part.remove_dir[2]],
                    }))
                  }
                  className="px-1.5 py-0.5 rounded text-[10px] font-semibold border bg-white border-slate-300 hover:bg-slate-100"
                  title="Reverse the removal direction for selected parts"
                >
                  Flip
                </button>
              </div>
              <label className="flex items-center gap-1.5 text-[10px] text-slate-700">
                <span>Distance</span>
                <input
                  type="range"
                  min={0}
                  max={maxDist}
                  step={stepDist}
                  value={Math.min(maxDist, bulkDistance ?? selectedParts[0]?.explode_dist ?? 0)}
                  onChange={(e) => setBulkDistance(parseFloat(e.target.value))}
                  className="flex-1 accent-[#E4572E]"
                />
                <span>{formatDim(Math.min(maxDist, bulkDistance ?? selectedParts[0]?.explode_dist ?? 0), units)}</span>
                <button
                  type="button"
                  onClick={() =>
                    updateSelectedParts(() => ({
                      explode_dist: Math.min(maxDist, bulkDistance ?? selectedParts[0]?.explode_dist ?? 0),
                    }))
                  }
                  className="px-1.5 py-0.5 rounded text-[10px] font-semibold border bg-white border-slate-300 hover:bg-slate-100"
                >
                  Apply
                </button>
              </label>
              <button
                type="button"
                onClick={() =>
                  updateSelectedParts(
                    (part) => ({
                      remove_dir: part.remove_dir,
                      explode_dist: part.explode_dist,
                    }),
                    true
                  )
                }
                className="w-full px-1.5 py-0.5 rounded text-[10px] font-semibold border border-blue-200 bg-white hover:bg-blue-100 text-[#0B2A4A]"
                title="Copy each selected part's direction and distance to matching part numbers in this step"
              >
                Apply to identical parts in this step
              </button>
              {onApplyIdenticalAllSteps && (
                <button
                  type="button"
                  onClick={() => {
                    const templates: Record<
                      string,
                      { remove_dir: [number, number, number]; explode_dist: number }
                    > = {};
                    for (const part of selectedParts) {
                      if (!templates[part.part_no]) {
                        templates[part.part_no] = {
                          remove_dir: part.remove_dir,
                          explode_dist: part.explode_dist,
                        };
                      }
                    }
                    if (Object.keys(templates).length > 0) {
                      onApplyIdenticalAllSteps(templates);
                    }
                  }}
                  className="w-full px-1.5 py-0.5 rounded text-[10px] font-semibold border border-[#3F7CCB]/40 bg-white hover:bg-blue-100 text-[#0B2A4A]"
                  title="Copy each selected part's direction and distance to matching part numbers across all unlocked steps"
                >
                  Apply to identical across all unlocked steps
                </button>
              )}
            </div>
          )}

          <div className="space-y-1">
            {step.parts.map((p) => {
              const isExpanded = expandedPartId === p.unit_id;
              const isGizmoActive = selectedGizmoUnitId === p.unit_id;
              const isPartLocated = Boolean(
                (locateUnitId && p.unit_id === locateUnitId) ||
                  p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
              );
              const activeAxisLabel =
                EXPLODE_AXES.find(
                  (ax) =>
                    p.remove_dir[0] * ax.vec[0] +
                      p.remove_dir[1] * ax.vec[1] +
                      p.remove_dir[2] * ax.vec[2] >
                    0.99
                )?.label ?? 'Custom';
              const customVecVal = customVecByUnit[p.unit_id] ?? '';

              return (
                <div
                  key={p.unit_id}
                  ref={(el) => {
                    partRowRefs.current[p.unit_id] = el;
                  }}
                  className={`rounded-md border transition-colors ${
                    isPartLocated
                      ? 'bg-orange-100/90 border-orange-400 ring-1 ring-orange-300'
                      : isGizmoActive
                        ? 'bg-blue-50 border-[#3F7CCB]'
                        : 'bg-slate-50/70 border-slate-200'
                  }`}
                >
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => {
                      setExpandedPartId(isExpanded ? null : p.unit_id);
                      onSelectPart?.(p.unit_id);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setExpandedPartId(isExpanded ? null : p.unit_id);
                        onSelectPart?.(p.unit_id);
                      }
                    }}
                    className="w-full px-2 py-1.5 flex items-center justify-between gap-1.5 text-left cursor-pointer"
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      <input
                        type="checkbox"
                        disabled={isLocked}
                        checked={selectedPartIds.has(p.unit_id)}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setSelectedPartIds((current) => {
                            const next = new Set(current);
                            if (checked) next.add(p.unit_id);
                            else next.delete(p.unit_id);
                            return next;
                          });
                          setBulkDistance(null);
                        }}
                        onClick={(e) => e.stopPropagation()}
                        aria-label={`Select ${p.part_no} for bulk edit`}
                        className="shrink-0"
                      />
                      <PartIcon
                        leafIds={p.leaf_ids}
                        partThumbnails={partThumbnails}
                        leafMeshIdByLeafId={leafMeshIdByLeafId}
                        size={24}
                        isLocated={isPartLocated}
                        label={p.part_no}
                      />
                      <span className={`font-semibold truncate ${isPartLocated ? 'text-orange-950' : 'text-[#0B2A4A]'}`}>
                        {p.part_no}
                      </span>
                      {p.manual_insertion ? (
                        <span
                          className="px-1 py-0.2 rounded bg-emerald-100 text-emerald-800 text-[10px] font-semibold shrink-0"
                          title={p.manual_reason || 'Accepted manual insertion'}
                        >
                          Manual
                        </span>
                      ) : p.collision_checked === false ? (
                        <span
                          className="px-1 py-0.2 rounded bg-slate-200 text-slate-700 text-[10px] font-semibold shrink-0"
                          title="Edited since last validation — click Validate to re-check clearance"
                        >
                          Unchecked
                        </span>
                      ) : p.collision_free === false ? (
                        <AlertTriangle size={11} className="text-amber-600 shrink-0" />
                      ) : null}
                    </div>
                    <span className="text-[10px] text-slate-600 shrink-0">
                      {activeAxisLabel} • {formatDim(p.explode_dist, units)}
                    </span>
                  </div>
                  {isExpanded && (
                    <div className="px-2 pb-1.5 pt-0.5 space-y-1 border-t border-slate-200/70">
                      <div className="flex items-center justify-between gap-1">
                        {p.role && (
                          <span className="px-1 py-0.2 rounded text-[10px] font-semibold bg-slate-200 text-slate-700">
                            {p.role}
                          </span>
                        )}
                        {onSelectGizmoUnit && (
                          <button
                            type="button"
                            disabled={isLocked}
                            onClick={() => onSelectGizmoUnit(isGizmoActive ? null : p.unit_id)}
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
                              isGizmoActive
                                ? 'bg-[#E4572E] text-white border-[#E4572E]'
                                : 'bg-[var(--color-surface)] border-[var(--color-border-strong)] text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)]'
                            }`}
                          >
                            {isGizmoActive ? 'Arrow on' : 'Move in 3D'}
                          </button>
                        )}
                      </div>
                      {p.manual_reason && (
                        <div
                          className={`px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                            p.manual_insertion
                              ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                              : 'bg-amber-50 border-amber-200 text-amber-900'
                          }`}
                        >
                          {p.manual_insertion ? 'Accepted 2-segment / manual: ' : 'Suggested route: '}
                          {p.manual_reason}
                        </div>
                      )}
                      {isGizmoActive && gizmoCollisionFree !== null && (
                        <div
                          className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
                            gizmoCollisionFree
                              ? 'bg-emerald-50 border-emerald-300 text-emerald-800'
                              : 'bg-red-50 border-red-300 text-red-800'
                          }`}
                        >
                          {gizmoCollisionFree
                            ? 'Live clearance: Clear'
                            : `Blocked by: ${gizmoBlockingParts.join(', ') || 'obstacle'}`}
                        </div>
                      )}
                      <div className="flex items-center gap-1 flex-wrap">
                        {EXPLODE_AXES.map((ax) => {
                          const dot =
                            p.remove_dir[0] * ax.vec[0] +
                            p.remove_dir[1] * ax.vec[1] +
                            p.remove_dir[2] * ax.vec[2];
                          const isActiveAxis = dot > 0.99;
                          return (
                            <button
                              key={ax.label}
                              type="button"
                              disabled={isLocked}
                              onClick={() => updatePart(p.unit_id, { remove_dir: ax.vec })}
                              className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border disabled:opacity-50 disabled:cursor-not-allowed ${
                                isActiveAxis
                                  ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                                  : 'bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white'
                              }`}
                            >
                              {ax.label}
                            </button>
                          );
                        })}
                        <input
                          type="range"
                          disabled={isLocked}
                          min={0}
                          max={maxDist}
                          step={stepDist}
                          aria-label={`Explode distance for ${p.part_no}`}
                          value={Math.min(maxDist, p.explode_dist)}
                          onChange={(e) => updatePart(p.unit_id, { explode_dist: parseFloat(e.target.value) })}
                          className="flex-1 min-w-[60px] accent-[#E4572E] disabled:opacity-50"
                        />
                        {p.explode_override && defaultPartByUnitId?.get(p.unit_id) && (
                          <button
                            type="button"
                            disabled={isLocked}
                            onClick={() => {
                              const def = defaultPartByUnitId.get(p.unit_id)!;
                              updatePart(
                                p.unit_id,
                                { remove_dir: def.remove_dir, explode_dist: def.explode_dist },
                                false
                              );
                            }}
                            className="px-1 py-0.5 rounded text-[10px] font-semibold bg-slate-200 hover:bg-slate-300 text-slate-700 disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            Reset
                          </button>
                        )}
                      </div>
                      <div className="flex items-center gap-1">
                        <Input
                          disabled={isLocked}
                          value={customVecVal}
                          onChange={(e) =>
                            setCustomVecByUnit((prev) => ({ ...prev, [p.unit_id]: e.target.value }))
                          }
                          placeholder="Custom X, Y, Z"
                          aria-label={`Custom direction for ${p.part_no}`}
                          containerClassName="flex-1"
                          className="min-h-7 py-0 text-[10px]"
                        />
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={isLocked}
                          onClick={() => {
                            const parts = customVecVal.split(',').map((v) => parseFloat(v.trim()));
                            if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
                              const len = Math.hypot(parts[0], parts[1], parts[2]);
                              if (len > 1e-6) {
                                updatePart(p.unit_id, {
                                  remove_dir: [parts[0] / len, parts[1] / len, parts[2] / len],
                                });
                                setCustomVecByUnit((prev) => {
                                  const next = { ...prev };
                                  delete next[p.unit_id];
                                  return next;
                                });
                              }
                            }
                          }}
                        >
                          Apply
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
};
