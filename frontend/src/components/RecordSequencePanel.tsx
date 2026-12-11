import React, { useMemo, useState } from 'react';
import { Plus } from 'lucide-react';
import { SequenceTriagePanel } from './StepEditorPanel';
import type {
  AssemblyNode,
  AssemblyStep,
  CategoryProfileChoice,
  JobStatus,
  JointSpec,
  MountingTree,
  SequenceConstraint,
  SequenceDiagnosticIssue,
  SequenceMatchReport,
  SequenceProvenance,
  SequenceStrategyChoice,
  SimulationBadge,
  StrategyScore,
  UnitChoice,
  UpAxisChoice,
} from '../types';
import { BaseAxisBanner, BaseSuggestion } from './recording/BaseAxisBanner';
import { MountingTreeTab } from './recording/MountingTreeTab';
import { PartsTreeTab } from './recording/PartsTreeTab';
import { RecordingToolbar, SelectionLevel } from './recording/RecordingToolbar';
import { SequenceStepsTab } from './recording/SequenceStepsTab';
import { AutoRecordGranularity, StrategyConfigBar } from './recording/StrategyConfigBar';

export type { AutoRecordGranularity, BaseSuggestion, SelectionLevel };

export const RecordSequencePanel: React.FC<{
  rootTree: AssemblyNode;
  mountingTree?: MountingTree | null;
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
  anchorConfirmed?: boolean;
  upAxis?: UpAxisChoice;
  upAxisSuggested?: UpAxisChoice | null;
  onConfirmBaseAndAxis?: (axis: UpAxisChoice) => void;
  onOpenBomRoles?: () => void;
  matchReport: SequenceMatchReport | null;
  autoRecordJob: JobStatus | null;
  autoRecordWarnings: string[];
  validationNote?: string | null;
  provenance?: SequenceProvenance | null;
  simBadge?: SimulationBadge | null;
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
  onStopUseBestAutoRecord?: () => void;
  onGroupFastener: (partNo: string) => void;
  onWatchPlayback: () => void;
  onClearSequence: () => void;
  onRequestClearSequence?: () => void;
  onHighlightIn3D: (node: AssemblyNode) => void;
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  onLocatePart?: (unitId: string) => void;
  onFitSelected?: () => void;
  advancedMode?: boolean;
}> = ({
  rootTree,
  mountingTree = null,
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
  anchorConfirmed = false,
  upAxis = '+Y',
  upAxisSuggested = null,
  onConfirmBaseAndAxis,
  onOpenBomRoles,
  matchReport,
  autoRecordJob,
  autoRecordWarnings,
  validationNote,
  provenance = null,
  simBadge = null,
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
  onStopUseBestAutoRecord,
  onWatchPlayback,
  onClearSequence,
  onRequestClearSequence,
  onHighlightIn3D,
  advancedMode = false,
}) => {
  const [recSubTab, setRecSubTab] = useState<'sequence' | 'tree' | 'mounting' | 'review'>('sequence');
  const [treeSearch, setTreeSearch] = useState('');
  const [editingDirUnitId, setEditingDirUnitId] = useState<string | null>(null);
  const [customAxisByUnit, setCustomAxisByUnit] = useState<Record<string, string>>({});
  const [insertTarget, setInsertTarget] = useState<{ stepIdx: number; index: number } | null>(null);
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
  const reviewIssueCount = diagnostics.filter((issue) => issue.severity !== 'info').length;
  const isAutoRunning = Boolean(
    autoRecordJob &&
      autoRecordJob.status !== 'done' &&
      autoRecordJob.status !== 'error' &&
      autoRecordJob.status !== 'cancelled'
  );

  const treeLimit = totalLeafCount > 1000 && !treeSearch ? 250 : rootTree.children.length;
  const visibleChildren = rootTree.children.slice(0, treeLimit);

  return (
    <div className="flex flex-col h-full text-xs">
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
          validating={validating}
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
          onValidateSequence={onValidateSequence}
        />
      </div>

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

      <BaseAxisBanner
        anchorConfirmed={anchorConfirmed}
        baseSuggestion={baseSuggestion}
        upAxis={upAxis}
        upAxisSuggested={upAxisSuggested}
        onConfirmBaseAndAxis={onConfirmBaseAndAxis}
        onConfirmBase={onConfirmBase}
      />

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
          <button
            onClick={() => setRecSubTab('mounting')}
            className={`px-2 py-0.5 ${
              recSubTab === 'mounting' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            Mounting
          </button>
          <button
            type="button"
            aria-label={`Review sequence${reviewIssueCount > 0 ? `, ${reviewIssueCount} issues` : ''}`}
            aria-current={recSubTab === 'review' ? 'page' : undefined}
            onClick={() => setRecSubTab('review')}
            className={`px-2 py-0.5 ${
              recSubTab === 'review' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            Review{reviewIssueCount > 0 ? ` (${reviewIssueCount})` : ''}
          </button>
        </div>
        {recSubTab === 'sequence' && (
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
        )}
      </div>

      <div className="flex-1 overflow-auto p-2 space-y-2">
        {recSubTab === 'sequence' ? (
          <SequenceStepsTab
            recordedSteps={recordedSteps}
            activeStepIdx={activeStepIdx}
            selectedSeqUnitId={selectedSeqUnitId}
            editingDirUnitId={editingDirUnitId}
            customAxisByUnit={customAxisByUnit}
            insertTarget={insertTarget}
            units={units}
            modelDiagMm={modelDiagMm}
            onSelectStep={onSelectStep}
            onRenameStep={onRenameStep}
            onSelectSeqPart={onSelectSeqPart}
            onRemoveSeqPart={onRemoveSeqPart}
            onMoveSeqPart={onMoveSeqPart}
            onUpdatePartDir={onUpdatePartDir}
            onSetEditingDirUnitId={setEditingDirUnitId}
            onSetCustomAxisByUnit={setCustomAxisByUnit}
            onSetInsertTarget={setInsertTarget}
          />
        ) : recSubTab === 'tree' ? (
          <PartsTreeTab
            rootTree={rootTree}
            visibleChildren={visibleChildren}
            treeLimit={treeLimit}
            treeSearch={treeSearch}
            totalLeafCount={totalLeafCount}
            remainingLeafCount={remainingLeafCount}
            sequencedLeafIds={sequencedLeafIds}
            onSearchChange={setTreeSearch}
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
        ) : recSubTab === 'mounting' ? (
          <MountingTreeTab mountingTree={mountingTree} />
        ) : (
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
            advancedMode={advancedMode}
          />
        )}
      </div>
    </div>
  );
};
