import React, { useMemo, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import type {
  AssemblyNode,
  AssemblyStep,
  CategoryProfileChoice,
  JobStatus,
  MountingTree,
  SequenceDiagnosticIssue,
  SequenceMatchReport,
  SequenceProvenance,
  SequenceStrategyChoice,
  SimulationBadge,
  StrategyScore,
  UnitChoice,
} from '../types';
import type { BaseSuggestion } from './recording/BaseAxisBanner';
import { RecordingToolbar, SelectionLevel } from './recording/RecordingToolbar';
import { AutoRecordGranularity, StrategyConfigBar } from './recording/StrategyConfigBar';

export type { AutoRecordGranularity, BaseSuggestion, SelectionLevel };

export const RecordSequencePanel: React.FC<{
  rootTree: AssemblyNode;
  mountingTree?: MountingTree | null;
  totalLeafCount: number;
  suppressedLeafIds?: Set<string>;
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
  onOpenBomRoles?: () => void;
  onOpenReviewStage?: () => void;
  matchReport: SequenceMatchReport | null;
  autoRecordJob: JobStatus | null;
  autoRecordWarnings: string[];
  onDismissWarnings?: () => void;
  provenance?: SequenceProvenance | null;
  simBadge?: SimulationBadge | null;
  diagnostics?: SequenceDiagnosticIssue[];
  strategy?: SequenceStrategyChoice;
  categoryProfile?: CategoryProfileChoice;
  fastenerOrder?: 'after_host' | 'batch_end';
  selectedStrategy?: Exclude<SequenceStrategyChoice, 'auto'> | null;
  strategyScores?: StrategyScore[];
  onChangeStrategy?: (s: SequenceStrategyChoice) => void;
  onChangeCategoryProfile?: (p: CategoryProfileChoice) => void;
  onChangeFastenerOrder?: (f: 'after_host' | 'batch_end') => void;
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
  onSelectStep: (idx: number) => void;
  onStartNewStep: () => void;
  onRenameStep: (idx: number, title: string) => void;
  onSelectSeqPart: (unitId: string | null) => void;
  onRemoveSeqPart: (stepIdx: number, unitId: string) => void;
  onMoveSeqPart: (fromStepIdx: number, unitId: string, toStepIdx: number, toIndex?: number) => void;
  onInsertNode: (node: AssemblyNode, stepIdx: number, insertAt?: number) => void;
  onUpdatePartDir: (stepIdx: number, unitId: string, dir: [number, number, number], dist?: number) => void;
  onAutoRecord: (mode: 'full' | 'remaining', granularity: AutoRecordGranularity, strategyOverride?: SequenceStrategyChoice) => void;
  onStopUseBestAutoRecord?: () => void;
  onGroupFastener: (partNo: string) => void;
  onWatchPlayback: () => void;
  onClearSequence: () => void;
  onRequestClearSequence?: () => void;
  onHighlightIn3D: (node: AssemblyNode) => void;
  locatedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  advancedMode?: boolean;
}> = ({
  rootTree,
  mountingTree = null,
  totalLeafCount,
  suppressedLeafIds,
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
  onOpenBomRoles,
  onOpenReviewStage,
  matchReport,
  autoRecordJob,
  autoRecordWarnings,
  onDismissWarnings,
  provenance = null,
  simBadge = null,
  diagnostics = [],
  strategy = 'auto',
  categoryProfile = 'generic',
  fastenerOrder = 'after_host',
  selectedStrategy = null,
  strategyScores = [],
  onChangeStrategy,
  onChangeCategoryProfile,
  onChangeFastenerOrder,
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
  onStopUseBestAutoRecord,
  onWatchPlayback,
  onClearSequence,
  onRequestClearSequence,
  onHighlightIn3D,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  advancedMode = false,
}) => {
  const [autoGranularity, setAutoGranularity] = useState<AutoRecordGranularity>('units');
  const [showAutoSetup, setShowAutoSetup] = useState(false);
  const [showViewOptions, setShowViewOptions] = useState(false);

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
  const isAutoRunning = Boolean(
    autoRecordJob &&
      autoRecordJob.status !== 'done' &&
      autoRecordJob.status !== 'error' &&
      autoRecordJob.status !== 'cancelled'
  );

  return (
    <div className="flex flex-col text-xs">
      <div className="p-2.5 border-b border-slate-200 space-y-2 bg-slate-50">
        <RecordingToolbar
          sequencedCount={sequencedCount}
          activeTotalCount={activeTotalCount}
          suppressedCount={suppressedLeafIds?.size ?? 0}
          remainingLeafCount={remainingLeafCount}
          pct={pct}
          canUndo={canUndo}
          canRedo={canRedo}
          hasSteps={recordedSteps.length > 0}
          provenance={provenance}
          simBadge={simBadge}
          selectionLevel={selectionLevel}
          matchIdenticalByGeometry={matchIdenticalByGeometry}
          showGhosts={showGhosts}
          xrayMode={xrayMode}
          selectedSeqUnitId={selectedSeqUnitId}
          showViewOptions={showViewOptions}
          onToggleViewOptions={() => setShowViewOptions((v) => !v)}
          onUndo={onUndo}
          onRedo={onRedo}
          onRequestClear={() => (onRequestClearSequence ?? onClearSequence)()}
          onChangeSelectionLevel={onChangeSelectionLevel}
          onToggleMatchGeometry={onToggleMatchGeometry}
          onToggleGhosts={onToggleGhosts}
          onToggleXray={onToggleXray}
          onHideSelected={onHideSelected}
          onIsolateSelected={onIsolateSelected}
          onUnhideAll={onUnhideAll}
        />

        <StrategyConfigBar
          advancedMode={advancedMode}
          showAutoSetup={showAutoSetup}
          onToggleAutoSetup={() => setShowAutoSetup((v) => !v)}
          sequencedCount={sequencedCount}
          remainingLeafCount={remainingLeafCount}
          isAutoRunning={isAutoRunning}
          recordedStepsCount={recordedSteps.length}
          autoGranularity={autoGranularity}
          onChangeAutoGranularity={setAutoGranularity}
          strategy={strategy}
          categoryProfile={categoryProfile}
          fastenerOrder={fastenerOrder}
          selectedStrategy={selectedStrategy}
          strategyScores={strategyScores}
          lineAxis={lineAxis}
          exposureBandMargin={exposureBandMargin}
          fastenerSuggestions={fastenerSuggestions}
          onOpenBomRoles={onOpenBomRoles}
          onChangeStrategy={onChangeStrategy}
          onChangeCategoryProfile={onChangeCategoryProfile}
          onChangeFastenerOrder={onChangeFastenerOrder}
          onChangeLineAxis={onChangeLineAxis}
          onChangeExposureBandMargin={onChangeExposureBandMargin}
          onAutoRecord={onAutoRecord}
          onStopUseBestAutoRecord={onStopUseBestAutoRecord}
          onGroupFastener={onGroupFastener}
          onWatchPlayback={onWatchPlayback}
        />
      </div>

      {autoRecordWarnings.length > 0 && (
        <div className="px-2.5 py-1.5 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-950 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 min-w-0 truncate" title={autoRecordWarnings[0]}>
            <AlertTriangle size={12} className="text-amber-600 shrink-0" />
            <span className="truncate">{autoRecordWarnings[0]}</span>
          </span>
          {onDismissWarnings && (
            <button
              type="button"
              onClick={onDismissWarnings}
              className="text-[11px] font-semibold text-slate-600 hover:underline shrink-0"
            >
              Dismiss
            </button>
          )}
        </div>
      )}

      {matchReport && (matchReport.missing_parts.length > 0 || matchReport.new_parts.length > 0) && (
        <div className="px-2 py-1.5 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-900 flex items-center justify-between">
          <span>
            <strong>Re-import:</strong> {matchReport.matched_count} matched
          </span>
          <span>
            {matchReport.missing_parts.length} missing · {matchReport.new_parts.length} new
          </span>
        </div>
      )}
    </div>
  );
};
