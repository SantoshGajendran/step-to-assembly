import React, { useMemo, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Crosshair,
  Eye,
  EyeOff,
  Layers,
  Plus,
  Redo2,
  Search,
  Sparkles,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import { SequenceTriagePanel } from './StepEditorPanel';
import type {
  AssemblyNode,
  AssemblyStep,
  CategoryProfileChoice,
  JobStatus,
  JointSpec,
  SequenceConstraint,
  SequenceDiagnosticIssue,
  SequenceMatchReport,
  SequenceStrategyChoice,
  StepPart,
  StrategyScore,
  UnitChoice,
} from '../types';
import { formatDim, fromDisplayUnits, toDisplayUnits } from '../utils/units';

export type SelectionLevel = 'part' | 'subassembly' | 'identical';
export type AutoRecordGranularity = 'units' | 'leaves';

const AXES: { label: string; vec: [number, number, number] }[] = [
  { label: '+X', vec: [1, 0, 0] },
  { label: '-X', vec: [-1, 0, 0] },
  { label: '+Y', vec: [0, 1, 0] },
  { label: '-Y', vec: [0, -1, 0] },
  { label: '+Z', vec: [0, 0, 1] },
  { label: '-Z', vec: [0, 0, -1] },
];

export interface BaseSuggestion {
  unit_id: string | null;
  part_no?: string;
  step_name?: string;
  instance_path?: string;
  volume_mm3?: number;
}

function collectLeafIds(node: AssemblyNode): string[] {
  if (node.node_type === 'part') return [node.id];
  return node.children.flatMap(collectLeafIds);
}

function matchesFilter(node: AssemblyNode, q: string): boolean {
  if (!q) return true;
  const low = q.toLowerCase();
  if (
    (node.part_no || '').toLowerCase().includes(low) ||
    (node.step_name || '').toLowerCase().includes(low)
  ) {
    return true;
  }
  return node.children.some((c) => matchesFilter(c, q));
}

const RecordTreeNode: React.FC<{
  node: AssemblyNode;
  depth: number;
  search: string;
  sequencedLeafIds: Set<string>;
  onHighlightIn3D: (node: AssemblyNode) => void;
  onAddNode: (node: AssemblyNode) => void;
}> = ({ node, depth, search, sequencedLeafIds, onHighlightIn3D, onAddNode }) => {
  const [open, setOpen] = useState(false);
  const visible = useMemo(() => matchesFilter(node, search), [node, search]);
  const leafIds = useMemo(() => collectLeafIds(node), [node]);
  const seqCount = useMemo(
    () => leafIds.reduce((acc, lid) => acc + (sequencedLeafIds.has(lid) ? 1 : 0), 0),
    [leafIds, sequencedLeafIds]
  );

  if (!visible || leafIds.length === 0) return null;

  const isSub = node.node_type === 'subassembly';
  const isFull = seqCount === leafIds.length;
  const isPartial = seqCount > 0 && seqCount < leafIds.length;
  const isExpanded = search.length > 0 || isPartial || open;

  return (
    <div>
      <div
        className={`px-2 py-1 flex items-center justify-between gap-1 hover:bg-slate-50 ${
          isFull ? 'opacity-55' : ''
        }`}
        style={{ paddingLeft: `${depth * 12 + 6}px` }}
      >
        <div
          className="flex items-center gap-1 min-w-0 flex-1 cursor-pointer"
          onClick={() => isSub && setOpen((o) => !o)}
        >
          {isSub ? (
            <span className="text-slate-400 shrink-0">
              {isExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
            </span>
          ) : (
            <span className="w-3 shrink-0" />
          )}
          <span
            className={`px-1 py-0.2 rounded text-[9px] font-bold shrink-0 ${
              isSub
                ? isFull
                  ? 'bg-emerald-100 text-emerald-800'
                  : isPartial
                  ? 'bg-amber-100 text-amber-800'
                  : 'bg-[#8FA9D0]/40 text-[#0B2A4A]'
                : isFull
                ? 'bg-emerald-100 text-emerald-800'
                : 'bg-slate-200 text-slate-700'
            }`}
          >
            {isSub ? `${seqCount}/${leafIds.length}` : isFull ? 'DONE' : 'PART'}
          </span>
          <span className="truncate font-medium text-slate-800">{node.part_no || node.step_name}</span>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            onClick={() => onHighlightIn3D(node)}
            className="px-1.5 py-0.5 rounded border border-slate-300 text-[10px] hover:bg-slate-100 flex items-center gap-0.5"
            title="Locate in 3D"
          >
            <Crosshair size={10} />
            3D
          </button>
          {!isFull && (
            <button
              onClick={() => onAddNode(node)}
              className="px-1.5 py-0.5 rounded bg-[#3F7CCB] text-white text-[10px] font-semibold"
              title={isSub ? 'Add remaining leaves of sub-assembly' : 'Add part to active step'}
            >
              +Add
            </button>
          )}
        </div>
      </div>

      {isSub && isExpanded && (
        <div>
          {node.children.map((c) => (
            <RecordTreeNode
              key={c.id}
              node={c}
              depth={depth + 1}
              search={search}
              sequencedLeafIds={sequencedLeafIds}
              onHighlightIn3D={onHighlightIn3D}
              onAddNode={onAddNode}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export const RecordSequencePanel: React.FC<{
  rootTree: AssemblyNode;
  totalLeafCount: number;
  suppressedLeafIds?: Set<string>;
  validating?: boolean;
  autoFixing?: boolean;
  onValidateSequence?: () => void;
  onAutoFixSequence?: () => void;
  recordedSteps: AssemblyStep[];
  activeStepIdx: number;
  selectedSeqUnitId: string | null;
  selectionLevel: SelectionLevel;
  matchIdenticalByGeometry: boolean;
  showGhosts: boolean;
  xrayMode: boolean;
  canUndo: boolean;
  canRedo: boolean;
  units: UnitChoice;
  modelDiagMm: number;
  baseSuggestion: BaseSuggestion | null;
  matchReport: SequenceMatchReport | null;
  autoRecordJob: JobStatus | null;
  autoRecordWarnings: string[];
  validationNote?: string | null;
  diagnostics?: SequenceDiagnosticIssue[];
  rungSummary?: string[];
  rawWarningsCount?: number;
  acceptedManualCount?: number;
  strategy?: SequenceStrategyChoice;
  categoryProfile?: CategoryProfileChoice;
  fastenerOrder?: 'after_host' | 'batch_end';
  selectedStrategy?: Exclude<SequenceStrategyChoice, 'auto'> | null;
  strategyScores?: StrategyScore[];
  onChangeStrategy?: (s: SequenceStrategyChoice) => void;
  onChangeCategoryProfile?: (p: CategoryProfileChoice) => void;
  onChangeFastenerOrder?: (f: 'after_host' | 'batch_end') => void;
  onJumpToDiagnostic?: (stepNumber: number, partNo?: string, blockedByIds?: string[]) => void;
  onAcceptManual?: (stepNumber: number, unitId: string, reason?: string | null) => void;
  onDismissWarnings?: () => void;
  joints?: JointSpec[];
  onConfirmJointGroup?: (groupKey: string, confirmed: boolean) => void;
  learnedRules?: SequenceConstraint[];
  onSaveLearnedRule?: (earlierPart: string, laterPart: string) => void;
  onRemoveLearnedRule?: (idx: number) => void;
  forcedPrecedence?: [string, string, string][];
  deadlockSccs?: string[][];
  lineAxis?: '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z' | null;
  exposureBandMargin?: number;
  onChangeLineAxis?: (ax: '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z' | null) => void;
  onChangeExposureBandMargin?: (m: number) => void;
  hardwareClusters: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onChangeSelectionLevel: (lvl: SelectionLevel) => void;
  onToggleMatchGeometry: () => void;
  onToggleGhosts: () => void;
  onToggleXray: () => void;
  onHideSelected: () => void;
  onIsolateSelected: () => void;
  onUnhideAll: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onConfirmBase: () => void;
  onSelectStep: (idx: number) => void;
  onStartNewStep: () => void;
  onRenameStep: (idx: number, title: string) => void;
  onSelectSeqPart: (unitId: string | null) => void;
  onRemoveSeqPart: (stepIdx: number, unitId: string) => void;
  onMoveSeqPart: (fromStepIdx: number, unitId: string, toStepIdx: number, toIndex?: number) => void;
  onInsertNode: (node: AssemblyNode, stepIdx: number, insertAt?: number) => void;
  onUpdatePartDir: (stepIdx: number, unitId: string, dir: [number, number, number], dist?: number) => void;
  onAutoRecord: (mode: 'full' | 'remaining', granularity: AutoRecordGranularity, strategyOverride?: SequenceStrategyChoice) => void;
  onGroupFastener: (partNo: string) => void;
  onWatchPlayback: () => void;
  onClearSequence: () => void;
  onHighlightIn3D: (node: AssemblyNode) => void;
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  onLocatePart?: (unitId: string) => void;
  onFitSelected?: () => void;
}> = ({
  rootTree,
  totalLeafCount,
  suppressedLeafIds,
  validating = false,
  autoFixing = false,
  onValidateSequence,
  onAutoFixSequence,
  recordedSteps,
  activeStepIdx,
  selectedSeqUnitId,
  selectionLevel,
  matchIdenticalByGeometry,
  showGhosts,
  xrayMode,
  canUndo,
  canRedo,
  units,
  modelDiagMm,
  baseSuggestion,
  matchReport,
  autoRecordJob,
  autoRecordWarnings,
  validationNote,
  diagnostics = [],
  rungSummary = [],
  rawWarningsCount = 0,
  acceptedManualCount = 0,
  strategy = 'auto',
  categoryProfile = 'generic',
  fastenerOrder = 'after_host',
  selectedStrategy = null,
  strategyScores = [],
  onChangeStrategy,
  onChangeCategoryProfile,
  onChangeFastenerOrder,
  onJumpToDiagnostic,
  onAcceptManual,
  onDismissWarnings,
  joints = [],
  onConfirmJointGroup,
  learnedRules = [],
  onSaveLearnedRule,
  onRemoveLearnedRule,
  forcedPrecedence = [],
  deadlockSccs = [],
  lineAxis = null,
  exposureBandMargin = 0.25,
  onChangeLineAxis,
  onChangeExposureBandMargin,
  hardwareClusters,
  onChangeSelectionLevel,
  onToggleMatchGeometry,
  onToggleGhosts,
  onToggleXray,
  onHideSelected,
  onIsolateSelected,
  onUnhideAll,
  onUndo,
  onRedo,
  onConfirmBase,
  onSelectStep,
  onStartNewStep,
  onRenameStep,
  onSelectSeqPart,
  onRemoveSeqPart,
  onMoveSeqPart,
  onInsertNode,
  onUpdatePartDir,
  onAutoRecord,
  onGroupFastener,
  onWatchPlayback,
  onClearSequence,
  onHighlightIn3D,
}) => {
  const [recSubTab, setRecSubTab] = useState<'sequence' | 'tree'>('sequence');
  const [treeSearch, setTreeSearch] = useState('');
  const [confirmClear, setConfirmClear] = useState(false);
  const [editingDirUnitId, setEditingDirUnitId] = useState<string | null>(null);
  const [customAxisByUnit, setCustomAxisByUnit] = useState<Record<string, string>>({});
  const [insertTarget, setInsertTarget] = useState<{ stepIdx: number; index: number } | null>(null);
  const [autoGranularity, setAutoGranularity] = useState<AutoRecordGranularity>('units');

  const fastenerSuggestions = useMemo(
    () =>
      hardwareClusters.filter((cluster) => {
        if (cluster.count < 4) return false;
        const clusterLeafIds = new Set(cluster.leaf_ids);
        const coveredLeafIds = new Set<string>();
        const ownerSteps = new Set<number>();
        recordedSteps.forEach((step, stepIdx) => {
          for (const part of step.parts) {
            if (part.part_no !== cluster.part_no) continue;
            const matchingIds = part.leaf_ids.filter((id) => clusterLeafIds.has(id));
            if (matchingIds.length === 0) continue;
            matchingIds.forEach((id) => coveredLeafIds.add(id));
            ownerSteps.add(stepIdx);
          }
        });
        const hasUnassignedParts = cluster.leaf_ids.some((id) => !coveredLeafIds.has(id));
        return hasUnassignedParts || ownerSteps.size !== 1;
      }),
    [hardwareClusters, recordedSteps]
  );

  const sequencedLeafIds = useMemo(() => {
    const s = new Set<string>();
    for (const st of recordedSteps) {
      for (const p of st.parts) {
        for (const lid of p.leaf_ids) {
          if (!suppressedLeafIds?.has(lid)) s.add(lid);
        }
      }
    }
    return s;
  }, [recordedSteps, suppressedLeafIds]);

  const activeTotalCount = Math.max(0, totalLeafCount - (suppressedLeafIds?.size ?? 0));
  const sequencedCount = sequencedLeafIds.size;
  const remainingLeafCount = Math.max(0, activeTotalCount - sequencedCount);
  const pct = activeTotalCount > 0 ? Math.round((sequencedCount / activeTotalCount) * 100) : 0;
  const isAutoRunning =
    autoRecordJob &&
    autoRecordJob.status !== 'done' &&
    autoRecordJob.status !== 'error' &&
    autoRecordJob.status !== 'cancelled';

  // Window top-level nodes when huge (> 1000 leaves) to keep DOM snappy
  const treeLimit = totalLeafCount > 1000 && !treeSearch ? 250 : rootTree.children.length;
  const visibleChildren = rootTree.children.slice(0, treeLimit);

  let globalCounter = 0;

  return (
    <div className="flex flex-col h-full text-xs">
      {/* Progress & Toolbar */}
      <div className="p-2.5 border-b border-slate-200 space-y-2 bg-slate-50">
        <div className="flex items-center justify-between">
          <span className="font-bold text-[#0B2A4A]">
            {sequencedCount} of {activeTotalCount} parts sequenced
            {(suppressedLeafIds?.size ?? 0) > 0 && (
              <span className="ml-1 text-[10px] font-normal text-amber-700">
                ({suppressedLeafIds?.size} suppressed)
              </span>
            )}
          </span>
          <div className="flex items-center gap-1">
            <button
              onClick={onUndo}
              disabled={!canUndo}
              className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
              title="Undo"
            >
              <Undo2 size={13} />
            </button>
            <button
              onClick={onRedo}
              disabled={!canRedo}
              className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
              title="Redo"
            >
              <Redo2 size={13} />
            </button>
            <button
              onClick={() => setConfirmClear(true)}
              disabled={recordedSteps.length === 0}
              className="p-1 rounded border border-slate-300 bg-white hover:bg-red-50 text-red-600 disabled:opacity-35"
              title="Clear sequence"
            >
              <Trash2 size={13} />
            </button>
          </div>
        </div>

        <div className="w-full h-1.5 bg-slate-200 rounded overflow-hidden">
          <div className="h-full bg-[#3F7CCB] transition-all" style={{ width: `${pct}%` }} />
        </div>
        {remainingLeafCount === 0 && activeTotalCount > 0 && (
          <div className="text-[11px] text-emerald-700 font-semibold">
            All {activeTotalCount} parts sequenced!
          </div>
        )}

        {/* Single Unified Click Selection Control */}
        <div className="space-y-1">
          <div className="grid grid-cols-3 gap-1">
            {([
              ['part', 'Part'],
              ['subassembly', 'Sub-assembly'],
              ['identical', 'All identical'],
            ] as const).map(([lvl, lbl]) => (
              <button
                key={lvl}
                onClick={() => onChangeSelectionLevel(lvl)}
                className={`py-1 rounded border text-[11px] font-semibold ${
                  selectionLevel === lvl
                    ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                    : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
          {selectionLevel === 'identical' && (
            <label className="flex items-center gap-1.5 text-[10px] text-slate-600">
              <input
                type="checkbox"
                checked={matchIdenticalByGeometry}
                onChange={onToggleMatchGeometry}
              />
              Match identical geometry (mesh) instead of Part No.
            </label>
          )}
        </div>

        {/* Dynamic Auto-Recorder Controls */}
        <div className="p-1.5 rounded bg-white border border-slate-200 space-y-1.5">
          <div className="grid grid-cols-2 gap-1">
            {onChangeStrategy && (
              <select
                value={strategy}
                onChange={(e) => onChangeStrategy(e.target.value as SequenceStrategyChoice)}
                aria-label="Build strategy"
                className="px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[10px] font-semibold text-[#0B2A4A]"
              >
                <option value="auto">Strategy: Auto (Best)</option>
                <option value="beam">Strategy: Beam Search</option>
                <option value="bottom_up">Strategy: Bottom-Up</option>
                <option value="inside_out">Strategy: Inside-Out</option>
                <option value="outside_in">Strategy: Reverse Disassembly</option>
                <option value="exposure_peel">Strategy: Exposure Peel</option>
                <option value="line_sweep">Strategy: Line Sweep</option>
                <option value="subassembly_first">Strategy: Sub-assembly</option>
                <option value="axial_stack">Strategy: Axial Stack</option>
              </select>
            )}
            {onChangeCategoryProfile && (
              <select
                value={categoryProfile}
                onChange={(e) => onChangeCategoryProfile(e.target.value as CategoryProfileChoice)}
                aria-label="Model profile"
                className="px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[10px] font-semibold text-slate-700"
              >
                <option value="generic">Profile: Generic CAD</option>
                <option value="enclosure">Profile: Cabinet / Enclosure</option>
                <option value="mechanical_frame">Profile: Mechanical Frame</option>
                <option value="electrical_panel">Profile: Electrical Panel</option>
              </select>
            )}
          </div>
          {(strategy === 'line_sweep' || strategy === 'exposure_peel') && (
            <div className="flex items-center gap-1.5 pt-0.5">
              {strategy === 'line_sweep' && onChangeLineAxis && (
                <label className="flex items-center gap-1 text-[9.5px] text-slate-700 font-semibold">
                  <span>Sweep:</span>
                  <select
                    value={lineAxis ?? ''}
                    onChange={(e) => {
                      const v = e.target.value;
                      onChangeLineAxis(v ? (v as '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z') : null);
                    }}
                    aria-label="Line sweep axis"
                    className="px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[9.5px] font-semibold text-[#0B2A4A]"
                  >
                    <option value="">Auto</option>
                    <option value="+X">+X</option>
                    <option value="-X">-X</option>
                    <option value="+Y">+Y</option>
                    <option value="-Y">-Y</option>
                    <option value="+Z">+Z</option>
                    <option value="-Z">-Z</option>
                  </select>
                </label>
              )}
              {onChangeExposureBandMargin && (
                <label className="flex items-center gap-1 text-[9.5px] text-slate-700 font-semibold">
                  <span>Band:</span>
                  <input
                    type="number"
                    min={0}
                    max={1}
                    step={0.05}
                    value={exposureBandMargin ?? 0.25}
                    onChange={(e) => {
                      const num = Number(e.target.value);
                      if (!Number.isNaN(num)) {
                        onChangeExposureBandMargin(Math.max(0, Math.min(1, num)));
                      }
                    }}
                    aria-label="Exposure band margin"
                    className="w-14 px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[9.5px] font-semibold text-[#0B2A4A]"
                  />
                </label>
              )}
            </div>
          )}
          <div className="flex items-center justify-between gap-1">
            <select
              value={autoGranularity}
              onChange={(e) => setAutoGranularity(e.target.value as AutoRecordGranularity)}
              aria-label="Auto-record granularity"
              className="flex-1 min-w-0 px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[10px] font-semibold text-slate-700"
            >
              <option value="units">Sub-asms + loose parts</option>
              <option value="leaves">Individual parts</option>
            </select>
            {onChangeFastenerOrder && (
              <select
                value={fastenerOrder}
                onChange={(e) => onChangeFastenerOrder(e.target.value as 'after_host' | 'batch_end')}
                aria-label="Fastener order preference"
                className="px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[10px] font-semibold text-slate-700"
                title="Fastener scheduling preference"
              >
                <option value="after_host">Fasteners: After Host</option>
                <option value="batch_end">Fasteners: Batch End</option>
              </select>
            )}
            <button
              onClick={() =>
                onAutoRecord(sequencedCount > 0 && remainingLeafCount > 0 ? 'remaining' : 'full', autoGranularity)
              }
              disabled={!!isAutoRunning}
              className="px-2 py-1 rounded bg-[#0B2A4A] hover:bg-[#133b66] text-white text-[10px] font-semibold flex items-center gap-1 disabled:opacity-50 shrink-0"
            >
              <Sparkles size={11} />
              {sequencedCount > 0 && remainingLeafCount > 0 ? 'Auto Rest' : 'Auto-Record'}
            </button>
          </div>
          {strategyScores.length > 0 && (
            <div className="flex flex-wrap gap-1 pt-0.5">
              {strategyScores.map((sc) => {
                const isWinner = selectedStrategy === sc.id;
                return (
                  <button
                    key={sc.id}
                    type="button"
                    disabled={!!isAutoRunning}
                    onClick={() => {
                      onChangeStrategy?.(sc.id);
                      onAutoRecord('full', autoGranularity, sc.id);
                    }}
                    className={`px-1.5 py-0.5 rounded text-[9px] font-semibold border transition-colors ${
                      isWinner
                        ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                        : 'bg-slate-50 text-slate-700 border-slate-300 hover:bg-blue-50'
                    }`}
                    title={`${sc.label}: ${sc.warnings} root issue(s), ${sc.steps} steps`}
                  >
                    {sc.label}: {sc.warnings === 0 ? '0 ✓' : `${sc.warnings}w`}
                  </button>
                );
              })}
            </div>
          )}
          {fastenerSuggestions.length > 0 && (
            <div className="p-1.5 rounded border border-amber-200 bg-amber-50/70 space-y-1">
              <div className="text-[10px] font-semibold text-amber-950">
                Repeated fasteners to group
              </div>
              {fastenerSuggestions.slice(0, 3).map((cluster) => (
                <button
                  key={`${cluster.part_no}-${cluster.mesh_id}`}
                  type="button"
                  onClick={() => onGroupFastener(cluster.part_no)}
                  className="w-full px-1.5 py-1 rounded border border-amber-200 bg-white hover:bg-amber-100 text-left text-[10px] font-semibold text-[#0B2A4A]"
                  title="Move identical loose fasteners into one sequence step; validate the result before export"
                >
                  Group {cluster.count} x {cluster.part_no} into one step
                </button>
              ))}
            </div>
          )}
          {recordedSteps.length > 0 && (
            <div className="flex items-center gap-1">
              <button
                onClick={onWatchPlayback}
                className="flex-1 py-1 rounded border border-emerald-600 bg-emerald-50 text-emerald-800 hover:bg-emerald-100 text-[10px] font-semibold flex items-center justify-center gap-1"
              >
                <Clapperboard size={11} />
                Watch playback
              </button>
              {onValidateSequence && (
                <button
                  onClick={onValidateSequence}
                  disabled={validating}
                  className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] text-[10px] font-semibold disabled:opacity-45"
                  title="Validate support & clearance without changing order"
                >
                  Validate
                </button>
              )}
            </div>
          )}
        </div>

        {/* Visibility / Reachability Controls */}
        <div className="flex items-center gap-1 flex-wrap">
          <button
            onClick={onToggleGhosts}
            className={`px-2 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
              showGhosts ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-500'
            }`}
          >
            {showGhosts ? <Eye size={11} /> : <EyeOff size={11} />}
            Ghosts
          </button>
          <button
            onClick={onToggleXray}
            className={`px-2 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
              xrayMode ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            <Layers size={11} />
            X-Ray
          </button>
          <button
            onClick={onHideSelected}
            disabled={!selectedSeqUnitId}
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold disabled:opacity-40"
          >
            Hide
          </button>
          <button
            onClick={onIsolateSelected}
            disabled={!selectedSeqUnitId}
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold disabled:opacity-40"
          >
            Isolate
          </button>
          <button
            onClick={onUnhideAll}
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold"
          >
            Show All
          </button>
        </div>
        <div className="text-[10px] text-slate-500">Click part in 3D or Shift+Drag for Box Select</div>
      </div>

      {/* Clear Confirmation */}
      {confirmClear && (
        <div className="p-2.5 bg-red-50 border-b border-red-200 flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold text-red-800">Clear entire recorded sequence?</span>
          <div className="flex gap-1">
            <button
              onClick={() => {
                onClearSequence();
                setConfirmClear(false);
              }}
              className="px-2 py-0.5 rounded bg-red-600 text-white font-semibold text-[11px]"
            >
              Confirm
            </button>
            <button
              onClick={() => setConfirmClear(false)}
              className="px-2 py-0.5 rounded bg-white border border-slate-300 text-[11px]"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Unified Sequence Warning Triage & Escalation Report */}
      <div className="px-2 py-1 border-b border-slate-200">
        <SequenceTriagePanel
          validationNote={validationNote}
          actionWarnings={autoRecordWarnings}
          diagnostics={diagnostics}
          rungSummary={rungSummary}
          rawWarningsCount={rawWarningsCount}
          acceptedManualCount={acceptedManualCount}
          autoFixing={autoFixing}
          onAutoFixSequence={onAutoFixSequence}
          onAcceptManual={onAcceptManual}
          onJumpToDiagnostic={onJumpToDiagnostic}
          onDismissWarnings={onDismissWarnings}
          joints={joints}
          onConfirmJointGroup={onConfirmJointGroup}
          learnedRules={learnedRules}
          onSaveLearnedRule={onSaveLearnedRule}
          onRemoveLearnedRule={onRemoveLearnedRule}
          forcedPrecedence={forcedPrecedence}
          deadlockSccs={deadlockSccs}
        />
      </div>

      {/* Re-import Match Review Banner */}
      {matchReport && (matchReport.missing_parts.length > 0 || matchReport.new_parts.length > 0) && (
        <div className="p-2 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-900">
          <strong>Re-import review:</strong> {matchReport.matched_count} matched,{' '}
          {matchReport.missing_parts.length} missing, {matchReport.new_parts.length} new parts.
        </div>
      )}

      {/* Base Plate Prompt */}
      {sequencedCount === 0 && baseSuggestion?.unit_id && (
        <div className="p-2.5 bg-[#FBF3D5] border-b border-[#0B2A4A]/30 space-y-1.5">
          <div className="font-bold text-[#0B2A4A]">1. Pick Base Plate</div>
          <div className="text-[11px] text-slate-700">
            Suggested (lowest, largest): <strong>{baseSuggestion.part_no}</strong>
          </div>
          <div className="flex gap-1.5">
            <button
              onClick={onConfirmBase}
              className="px-2.5 py-1 rounded bg-[#0B2A4A] text-white font-semibold text-[11px] flex items-center gap-1"
            >
              <Check size={12} />
              Confirm {baseSuggestion.part_no}
            </button>
            <span className="text-[10px] text-slate-500 self-center">or click in 3D</span>
          </div>
        </div>
      )}

      {/* Record Sub-Tab Switcher: [Sequence | Tree] */}
      <div className="px-2.5 py-1.5 border-b border-slate-200 flex items-center justify-between gap-2 bg-white">
        <div className="flex rounded border border-slate-300 overflow-hidden text-[11px] font-semibold">
          <button
            onClick={() => setRecSubTab('sequence')}
            className={`px-2 py-0.5 ${
              recSubTab === 'sequence' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            Sequence ({recordedSteps.length})
          </button>
          <button
            onClick={() => setRecSubTab('tree')}
            className={`px-2 py-0.5 ${
              recSubTab === 'tree' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            Tree ({remainingLeafCount} left)
          </button>
        </div>
        <button
          onClick={() => {
            setRecSubTab('sequence');
            onStartNewStep();
          }}
          className="px-2 py-1 rounded bg-[#3F7CCB] text-white font-semibold text-[11px] flex items-center gap-1 shrink-0"
        >
          <Plus size={12} />
          Start new step
        </button>
      </div>

      {/* Full-Height Active Record Sub-View (Sequence Steps or Expandable Parts Tree) */}
      <div className="flex-1 overflow-auto p-2 space-y-2">
        {recSubTab === 'sequence' ? (
          <>
            {recordedSteps.map((st, sIdx) => {
          const isTarget = sIdx === activeStepIdx;
          const stepHasWarning = st.parts.some(
            (p) =>
              (p.confidence !== null && p.confidence !== undefined && p.confidence < 0.6) ||
              (p.collision_free === false && !p.manual_insertion)
          );
          return (
            <div
              key={`${st.step_number}-${sIdx}`}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const raw = e.dataTransfer.getData('application/json');
                if (!raw) return;
                const d = JSON.parse(raw);
                if (d.unitId) onMoveSeqPart(d.fromStepIdx, d.unitId, sIdx);
              }}
              className={`rounded-lg border p-2 ${
                isTarget
                  ? 'border-[#3F7CCB] bg-blue-50/40'
                  : stepHasWarning
                  ? 'border-amber-300 bg-amber-50/30'
                  : 'border-slate-200 bg-white'
              }`}
            >
              <div className="flex items-center gap-1.5 mb-1.5">
                <button
                  onClick={() => onSelectStep(sIdx)}
                  className={`px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 ${
                    isTarget ? 'bg-[#3F7CCB] text-white' : 'bg-slate-200 text-slate-700'
                  }`}
                  title="Add clicked parts to this step"
                >
                  S{st.step_number}
                </button>
                <input
                  type="text"
                  value={st.title}
                  onChange={(e) => onRenameStep(sIdx, e.target.value)}
                  className="flex-1 min-w-0 px-1.5 py-0.5 text-[11px] font-bold text-[#0B2A4A] bg-transparent border border-transparent hover:border-slate-300 focus:border-[#3F7CCB] focus:bg-white rounded focus:outline-none"
                />
                {st.source && (
                  <span className="px-1 py-0.2 rounded bg-slate-100 text-slate-500 text-[9px] font-semibold uppercase shrink-0">
                    {st.source}
                  </span>
                )}
              </div>

              <div className="space-y-1">
                {st.parts.map((p: StepPart, pIdx: number) => {
                  globalCounter += 1;
                  const isSel = selectedSeqUnitId === p.unit_id;
                  const isEditingDir = editingDirUnitId === p.unit_id;
                  const customAxisVal = customAxisByUnit[p.unit_id] ?? p.remove_dir.map((v) => v.toFixed(2)).join(',');
                  const dispDist = Math.round(toDisplayUnits(p.explode_dist, units) * 100) / 100;
                  return (
                    <div
                      key={p.unit_id}
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.setData(
                          'application/json',
                          JSON.stringify({ fromStepIdx: sIdx, unitId: p.unit_id })
                        );
                      }}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        const raw = e.dataTransfer.getData('application/json');
                        if (!raw) return;
                        const d = JSON.parse(raw);
                        if (d.unitId && d.unitId !== p.unit_id) {
                          onMoveSeqPart(d.fromStepIdx, d.unitId, sIdx, pIdx);
                        }
                      }}
                      onClick={() => onSelectSeqPart(p.unit_id)}
                      className={`p-1.5 rounded border text-[11px] cursor-pointer ${
                        isSel
                          ? 'bg-[#FBF3D5] border-[#0B2A4A]'
                          : p.collision_free === false && !p.manual_insertion
                          ? 'bg-amber-50 border-amber-300'
                          : 'bg-slate-50 border-slate-200 hover:border-slate-300'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <div className="flex items-center gap-1 min-w-0">
                          <span className="font-bold text-slate-500 w-5 shrink-0">{globalCounter}.</span>
                          <span className="font-semibold text-[#0B2A4A] truncate">{p.part_no}</span>
                          {p.role && (
                            <span
                              className={`px-1 py-0.2 rounded text-[9px] font-semibold shrink-0 ${
                                p.confidence !== null && p.confidence !== undefined && p.confidence < 0.6
                                  ? 'bg-amber-100 text-amber-800'
                                  : 'bg-slate-200 text-slate-700'
                              }`}
                              title={p.confidence ? `Confidence ${Math.round(p.confidence * 100)}%` : undefined}
                            >
                              {p.role}
                            </span>
                          )}
                          {p.manual_insertion ? (
                            <span
                              title={p.manual_reason || 'Accepted manual insertion'}
                              className="px-1 rounded bg-emerald-100 text-emerald-800 text-[8.5px] font-semibold shrink-0"
                            >
                              Manual
                            </span>
                          ) : p.collision_checked === false ? (
                            <span
                              title="Edited since last validation — click Validate to re-check clearance"
                              className="px-1 rounded bg-slate-200 text-slate-600 text-[8.5px] font-semibold shrink-0"
                            >
                              Unchecked
                            </span>
                          ) : p.collision_free === false ? (
                            <span title="Clearance interlock warning" className="inline-flex shrink-0">
                              <AlertTriangle size={11} className="text-amber-600" />
                            </span>
                          ) : null}
                        </div>
                        <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                          <button
                            onClick={() => setInsertTarget({ stepIdx: sIdx, index: pIdx })}
                            className="px-1 rounded text-[10px] text-slate-500 hover:bg-slate-200"
                            title="Insert next clicked/selected part before this"
                          >
                            +Before
                          </button>
                          <button
                            onClick={() => setEditingDirUnitId(isEditingDir ? null : p.unit_id)}
                            className="px-1 rounded text-[10px] text-[#3F7CCB] hover:bg-blue-100 font-semibold"
                            title="Override install direction"
                          >
                            Dir
                          </button>
                          <button
                            onClick={() => onRemoveSeqPart(sIdx, p.unit_id)}
                            className="p-0.5 rounded text-red-600 hover:bg-red-100"
                            title="Remove from sequence"
                          >
                            <X size={11} />
                          </button>
                        </div>
                      </div>

                      {isEditingDir && (
                        <div className="mt-1.5 pt-1.5 border-t border-slate-200 space-y-1" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center gap-1 flex-wrap">
                            {AXES.map((ax) => {
                              const dot =
                                p.remove_dir[0] * ax.vec[0] +
                                p.remove_dir[1] * ax.vec[1] +
                                p.remove_dir[2] * ax.vec[2];
                              const activeAx = dot > 0.99;
                              return (
                                <button
                                  key={ax.label}
                                  onClick={() => {
                                    setCustomAxisByUnit((prev) => {
                                      const next = { ...prev };
                                      delete next[p.unit_id];
                                      return next;
                                    });
                                    onUpdatePartDir(sIdx, p.unit_id, ax.vec);
                                  }}
                                  className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
                                    activeAx
                                      ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                                      : 'bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white'
                                  }`}
                                >
                                  {ax.label}
                                </button>
                              );
                            })}
                            <input
                              type="number"
                              min={0}
                              step="any"
                              value={dispDist}
                              onChange={(e) => {
                                const valMm = fromDisplayUnits(parseFloat(e.target.value) || 0, units);
                                onUpdatePartDir(
                                  sIdx,
                                  p.unit_id,
                                  p.remove_dir,
                                  Math.max(0, Math.min(Math.max(1200, modelDiagMm * 2), valMm))
                                );
                              }}
                              className="w-16 px-1 py-0.5 text-[10px] border border-slate-300 rounded bg-white"
                              title={`Travel distance (${formatDim(p.explode_dist, units)})`}
                            />
                          </div>
                          <div className="flex items-center gap-1">
                            <input
                              type="text"
                              value={customAxisVal}
                              onChange={(e) =>
                                setCustomAxisByUnit((prev) => ({ ...prev, [p.unit_id]: e.target.value }))
                              }
                              placeholder="dx,dy,dz"
                              className="flex-1 px-1.5 py-0.5 text-[10px] border border-slate-300 rounded bg-white"
                            />
                            <button
                              onClick={() => {
                                const parts = customAxisVal.split(',').map((v) => parseFloat(v.trim()));
                                if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
                                  const len = Math.hypot(parts[0], parts[1], parts[2]);
                                  if (len > 1e-6) {
                                    onUpdatePartDir(sIdx, p.unit_id, [parts[0] / len, parts[1] / len, parts[2] / len]);
                                    setCustomAxisByUnit((prev) => {
                                      const next = { ...prev };
                                      delete next[p.unit_id];
                                      return next;
                                    });
                                  }
                                }
                              }}
                              className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white text-[10px] font-semibold"
                            >
                              Set Axis
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}

            {insertTarget && (
              <div className="p-1.5 rounded bg-blue-50 border border-[#3F7CCB] text-[10px] flex items-center justify-between">
                <span>
                  Inserting before item #{insertTarget.index + 1} in S{insertTarget.stepIdx + 1}
                </span>
                <button onClick={() => setInsertTarget(null)} className="text-slate-600 font-bold">
                  Cancel
                </button>
              </div>
            )}
          </>
        ) : (
          <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
            <div className="p-1.5 border-b border-slate-100 relative">
              <Search size={12} className="absolute left-3 top-3 text-slate-400" />
              <input
                type="text"
                value={treeSearch}
                onChange={(e) => setTreeSearch(e.target.value)}
                placeholder="Filter parts or sub-assemblies..."
                className="w-full pl-6 pr-2 py-1 text-[11px] bg-slate-50 border border-slate-200 rounded focus:outline-none focus:border-[#3F7CCB]"
              />
            </div>
            <div className="divide-y divide-slate-100">
              {visibleChildren.map((node) => (
                <RecordTreeNode
                  key={node.id}
                  node={node}
                  depth={0}
                  search={treeSearch}
                  sequencedLeafIds={sequencedLeafIds}
                  onHighlightIn3D={onHighlightIn3D}
                  onAddNode={(targetNode) => {
                    if (insertTarget) {
                      onInsertNode(targetNode, insertTarget.stepIdx, insertTarget.index);
                      setInsertTarget(null);
                    } else {
                      onInsertNode(targetNode, activeStepIdx);
                    }
                  }}
                />
              ))}
              {rootTree.children.length > treeLimit && (
                <div className="p-2 text-center text-[10px] text-slate-500">
                  Showing first {treeLimit} of {rootTree.children.length} units — use filter to locate parts.
                </div>
              )}
              {remainingLeafCount === 0 && (
                <div className="p-2 text-center text-[11px] text-emerald-700 font-semibold">
                  All {totalLeafCount} parts sequenced!
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
