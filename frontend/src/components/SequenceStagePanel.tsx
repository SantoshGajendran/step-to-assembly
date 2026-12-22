import React, { useMemo, useState } from 'react';
import { ChevronDown, GitCompare } from 'lucide-react';
import type {
  AssemblyNode,
  AssemblyStep,
  BuildVariant,
  JobStatus,
  ProjectSettings,
  SequenceDiagnosticIssue,
  SequenceStrategyChoice,
  SimulationBadge,
  StrategyScore,
} from '../types';
import { AssemblyTree } from './AssemblyTree';
import { MountingTreeTab } from './recording/MountingTreeTab';
import {
  AutoRecordGranularity,
  StrategyConfigBar,
} from './recording/StrategyConfigBar';
import { StepListEditor } from './StepEditorPanel';
import { Badge, Button, DropdownMenu, DropdownMenuItem, Input, Select } from './ui';

export interface SequenceStagePanelProps {
  result: import('../types').ImportResult;
  tab: 'steps' | 'tree' | 'mounting';
  onSelectTab: (tab: 'steps' | 'tree' | 'mounting') => void;
  recordMode: boolean;
  onTogglePickMode: () => void;
  activeSteps: AssemblyStep[];
  recordedSteps: AssemblyStep[];
  sequenceSource: 'automatic' | 'recorded';
  variantsList: BuildVariant[];
  activeVariant: BuildVariant | null;
  variantBadges: Record<string, SimulationBadge>;
  dirty: boolean;
  isExportRunning: boolean;
  allLeaves: AssemblyNode[];
  suppressedLeafSet: Set<string>;
  activeStepIdx: number | null;
  buildPlaybackMode: boolean;
  playbackCounterInfo: { stepIdx: number } | null;
  hoveredId: string | null;
  selectedId: string | null;
  canUndo: boolean;
  canRedo: boolean;
  autoRecordJob: JobStatus | null;
  autoRecordWarnings: string[];
  validationNote: string | null;
  sequenceDiagnostics: SequenceDiagnosticIssue[];
  selectedStrategy: Exclude<SequenceStrategyChoice, 'auto'> | null;
  strategyScores: StrategyScore[];
  simBadge: SimulationBadge | null;
  hardwareClusters: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  locateUnitId: string | null;
  locatedLeafIds: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  reachableNextCount: number;
  validatingSeq: boolean;
  autoFixing: boolean;
  advancedMode: boolean;
  onSelectVariant: (variantId: string) => void;
  onCreateVariant: (name: string, sourceMode: 'duplicate' | 'baseline' | 'empty') => void;
  onRenameVariant: (variantId: string, name: string) => void;
  onDeleteVariant: (variantId: string) => void;
  onOpenCompareBuilds: () => void;
  onUpgradeValidationRules: () => void;
  onUpdateSettings: (patch: Partial<ProjectSettings>) => void;
  onOpenBomRoles: () => void;
  onOpenReviewStage: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onStartNewStep: (insertAt?: number) => void;
  onInsertNode: (node: AssemblyNode, stepIdx: number) => void;
  onAutoRecord: (mode: 'full' | 'remaining', granularity: AutoRecordGranularity, strategyOverride?: SequenceStrategyChoice) => void;
  onGroupFastener: (partNo: string) => void;
  onPreviewCluster?: (leafIds: string[]) => void;
  onWatchPlayback: () => void;
  onRequestClearSequence: () => void;
  onResetToAuto: () => void;
  onRerunSelectedSteps: (stepNums: number[], stratOverride?: SequenceStrategyChoice) => void;
  onSelectStep: (idx: number) => void;
  onHoverPart: (id: string | null) => void;
  onSelectPart: (id: string | null) => void;
  onFitSelected: () => void;
  onMovePart: (fromIdx: number, unitId: string, toIdx: number, toPartIdx?: number) => void;
  onReorderStep: (idx: number, delta: -1 | 1) => void;
  onSplitStep: (idx: number) => void;
  onMergeNext: (idx: number) => void;
  onToggleLock: (idx: number) => void;
  onRemovePart: (stepIdx: number, unitId: string) => void;
  onSetSelectedId: (id: string | null) => void;
}

export const SequenceStagePanel: React.FC<SequenceStagePanelProps> = ({
  result,
  tab,
  onSelectTab,
  recordMode,
  onTogglePickMode,
  activeSteps,
  recordedSteps,
  sequenceSource,
  variantsList,
  activeVariant,
  variantBadges,
  dirty,
  isExportRunning,
  allLeaves,
  suppressedLeafSet,
  activeStepIdx,
  buildPlaybackMode,
  playbackCounterInfo,
  hoveredId,
  selectedId,
  canUndo,
  canRedo,
  autoRecordJob,
  autoRecordWarnings,
  validationNote,
  sequenceDiagnostics,
  selectedStrategy,
  strategyScores,
  simBadge,
  hardwareClusters,
  locateUnitId,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  reachableNextCount,
  validatingSeq,
  autoFixing,
  advancedMode,
  onSelectVariant,
  onCreateVariant,
  onRenameVariant,
  onDeleteVariant,
  onOpenCompareBuilds,
  onUpgradeValidationRules,
  onUpdateSettings,
  onOpenBomRoles,
  onOpenReviewStage,
  onUndo,
  onRedo,
  onStartNewStep,
  onInsertNode,
  onAutoRecord,
  onGroupFastener,
  onPreviewCluster,
  onWatchPlayback,
  onRequestClearSequence,
  onResetToAuto,
  onRerunSelectedSteps,
  onSelectStep,
  onHoverPart,
  onSelectPart,
  onFitSelected,
  onMovePart,
  onReorderStep,
  onSplitStep,
  onMergeNext,
  onToggleLock,
  onRemovePart,
  onSetSelectedId,
}) => {
  const [variantDialog, setVariantDialog] = useState<{
    mode: 'create' | 'rename';
    name: string;
    sourceMode: 'duplicate' | 'baseline' | 'empty';
  } | null>(null);
  const [autoGranularity, setAutoGranularity] = useState<AutoRecordGranularity>('units');
  const [showAutoSetup, setShowAutoSetup] = useState(false);

  const sequencedLeafIds = useMemo(() => {
    const s = new Set<string>();
    for (const st of activeSteps) {
      for (const p of st.parts) {
        for (const lid of p.leaf_ids) {
          if (!suppressedLeafSet.has(lid)) s.add(lid);
        }
      }
    }
    return s;
  }, [activeSteps, suppressedLeafSet]);

  const fastenerSuggestions = useMemo(
    () =>
      hardwareClusters.filter((cluster) => {
        if (cluster.count < 4) return false;
        const clusterLeafIds = new Set(cluster.leaf_ids);
        const coveredLeafIds = new Set<string>();
        const ownerSteps = new Set<number>();
        activeSteps.forEach((step, stepIdx) => {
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
    [hardwareClusters, activeSteps]
  );

  const activeTotalCount = Math.max(0, allLeaves.length - suppressedLeafSet.size);
  const sequencedCount = sequencedLeafIds.size;
  const remainingLeafCount = Math.max(0, activeTotalCount - sequencedCount);
  const pct = activeTotalCount > 0 ? Math.round((sequencedCount / activeTotalCount) * 100) : 0;
  const isAutoRunning = Boolean(
    autoRecordJob &&
      autoRecordJob.status !== 'done' &&
      autoRecordJob.status !== 'error' &&
      autoRecordJob.status !== 'cancelled'
  );
  const provenance = result.recorded_sequence?.provenance ?? null;

  return (
    <div className="flex flex-col flex-1 min-h-0">
      <nav className="workbench-panel-tabs" aria-label="Sequence views">
        <button
          type="button"
          data-testid="workspace-nav-steps"
          aria-current={tab === 'steps' ? 'page' : undefined}
          onClick={() => onSelectTab('steps')}
          className={tab === 'steps' ? 'active' : ''}
        >
          Steps <span>{activeSteps.length}</span>
        </button>
        <button
          type="button"
          data-testid="workspace-nav-tree"
          aria-current={tab === 'tree' ? 'page' : undefined}
          onClick={() => onSelectTab('tree')}
          className={tab === 'tree' ? 'active' : ''}
        >
          Tree <span>{remainingLeafCount > 0 ? `${remainingLeafCount} left` : result.tree.children.length}</span>
        </button>
        <button
          type="button"
          aria-current={tab === 'mounting' ? 'page' : undefined}
          onClick={() => onSelectTab('mounting')}
          className={tab === 'mounting' ? 'active' : ''}
        >
          Mounting
        </button>
      </nav>

      {tab === 'steps' && (
        <div className="px-2.5 py-2 border-b border-[var(--color-border)] bg-[var(--color-surface-subtle)] space-y-2 text-[11px]">
          <div className="flex items-center justify-between gap-1.5">
            <div className="flex items-center gap-1.5 min-w-0 flex-1">
              <span className="font-semibold text-[var(--color-text-muted)] shrink-0">Build:</span>
              {variantsList.length > 0 ? (
                <Select
                  selectSize="sm"
                  data-testid="variant-selector"
                  value={activeVariant?.variant_id ?? ''}
                  disabled={isExportRunning}
                  onChange={(e) => onSelectVariant(e.target.value)}
                  aria-label="Working build"
                  className="min-w-0 flex-1 font-semibold text-[var(--color-brand)]"
                >
                  {variantsList.map((v) => {
                    const vb = variantBadges[v.variant_id];
                    const statusLabel =
                      vb && vb.status !== 'not_simulated'
                        ? ` • ${
                            vb.status === 'passed'
                              ? 'Verified'
                              : vb.status === 'passed_with_unchecked'
                              ? 'Partial'
                              : vb.status === 'stale'
                              ? 'Stale'
                              : vb.status === 'failed'
                              ? 'Failed'
                              : vb.status
                          }`
                        : '';
                    return (
                      <option key={v.variant_id} value={v.variant_id}>
                        {v.name} ({v.steps.length} steps{statusLabel})
                      </option>
                    );
                  })}
                </Select>
              ) : (
                <Badge tone="info">
                  {sequenceSource === 'recorded' && recordedSteps.length > 0 ? 'Edited' : 'Auto'}
                </Badge>
              )}
              <Badge tone={dirty ? 'warning' : 'success'} className="shrink-0">
                {dirty ? 'Unsaved' : 'Saved'}
              </Badge>
            </div>
          </div>

          <div className="flex items-center gap-1.5 flex-wrap">
            <Button
              variant="secondary"
              size="sm"
              data-testid="create-build-variant"
              disabled={isExportRunning}
              onClick={() =>
                setVariantDialog({
                  mode: 'create',
                  name: `Build Option ${variantsList.length + 1}`,
                  sourceMode: 'duplicate',
                })
              }
            >
              New build
            </Button>
            <DropdownMenu
              align="left"
              direction="down"
              triggerAriaLabel="Manage builds"
              triggerClassName="ui-btn ui-btn-secondary ui-btn-sm"
              trigger={
                <>
                  Manage builds <ChevronDown size={12} aria-hidden="true" />
                </>
              }
            >
              {({ close }) => (
                <>
                  {activeVariant && (
                    <>
                      <DropdownMenuItem
                        disabled={isExportRunning}
                        onClick={() => {
                          close();
                          onCreateVariant(`${activeVariant.name} (Copy)`, 'duplicate');
                        }}
                      >
                        Duplicate build
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        disabled={isExportRunning}
                        onClick={() => {
                          close();
                          setVariantDialog({
                            mode: 'rename',
                            name: activeVariant.name,
                            sourceMode: 'duplicate',
                          });
                        }}
                      >
                        Rename build
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        danger
                        disabled={isExportRunning || variantsList.length <= 1}
                        onClick={() => {
                          close();
                          onDeleteVariant(activeVariant.variant_id);
                        }}
                      >
                        Delete build
                      </DropdownMenuItem>
                    </>
                  )}
                  {variantsList.length >= 2 && (
                    <DropdownMenuItem
                      icon={<GitCompare size={13} />}
                      onClick={() => {
                        close();
                        onOpenCompareBuilds();
                      }}
                    >
                      Compare builds
                    </DropdownMenuItem>
                  )}
                </>
              )}
            </DropdownMenu>
            <span className="ml-auto text-[11px] font-medium text-[var(--color-text-subtle)] tabular-nums">
              {sequencedCount}/{activeTotalCount} parts
            </span>
          </div>

          <div className="w-full h-1 bg-slate-200 rounded overflow-hidden">
            <div className="h-full bg-[#3F7CCB] transition-all" style={{ width: `${pct}%` }} />
          </div>

          {(provenance || (simBadge && simBadge.status !== 'not_simulated')) && (
            <div data-testid="provenance-status-strip" className="flex flex-wrap gap-1 text-[10px] font-semibold">
              {provenance && (
                <>
                  <span
                    className={`px-1.5 py-0.5 rounded border ${
                      provenance.generation_state === 'valid'
                        ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                        : provenance.generation_state === 'needs_review'
                          ? 'bg-amber-50 border-amber-200 text-amber-800'
                          : 'bg-red-50 border-red-200 text-red-800'
                    }`}
                  >
                    State: {provenance.generation_state}
                  </span>
                  <span className="px-1.5 py-0.5 rounded bg-blue-50 border border-blue-200 text-[#0B2A4A]">
                    Strategy: {provenance.strategy_conformance}
                  </span>
                  <span
                    className={`px-1.5 py-0.5 rounded border ${
                      provenance.physical_status === 'clean'
                        ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                        : 'bg-amber-50 border-amber-200 text-amber-800'
                    }`}
                  >
                    Physical: {provenance.physical_status}
                  </span>
                </>
              )}
              {simBadge && simBadge.status !== 'not_simulated' && (
                <span
                  className={`px-1.5 py-0.5 rounded border ${
                    simBadge.status === 'passed' || simBadge.status === 'passed_with_unchecked'
                      ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                      : simBadge.status === 'stale'
                        ? 'bg-amber-50 border-amber-200 text-amber-800'
                        : 'bg-slate-50 border-slate-300 text-slate-700'
                  }`}
                >
                  Sim: {simBadge.label}
                </span>
              )}
            </div>
          )}

          {variantDialog && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (variantDialog.mode === 'create') {
                  onCreateVariant(variantDialog.name, variantDialog.sourceMode);
                } else if (activeVariant) {
                  onRenameVariant(activeVariant.variant_id, variantDialog.name);
                }
                setVariantDialog(null);
              }}
              className="p-2 rounded-lg border border-[var(--color-info-border)] bg-[var(--color-info-soft)] space-y-1.5"
            >
              <div className="flex items-center gap-1.5 flex-wrap">
                <Input
                  value={variantDialog.name}
                  onChange={(e) =>
                    setVariantDialog((prev) => (prev ? { ...prev, name: e.target.value } : prev))
                  }
                  aria-label="Build name"
                  containerClassName="flex-1 min-w-[120px]"
                  autoFocus
                />
                {variantDialog.mode === 'create' && (
                  <Select
                    selectSize="sm"
                    value={variantDialog.sourceMode}
                    onChange={(e) =>
                      setVariantDialog((prev) =>
                        prev
                          ? { ...prev, sourceMode: e.target.value as 'duplicate' | 'baseline' | 'empty' }
                          : prev
                      )
                    }
                    aria-label="Copy from"
                  >
                    <option value="duplicate">Copy current</option>
                    <option value="baseline">From auto</option>
                    <option value="empty">Empty</option>
                  </Select>
                )}
                <Button type="submit" variant="primary" size="sm">
                  {variantDialog.mode === 'create' ? 'Create' : 'Save'}
                </Button>
                <Button variant="secondary" size="sm" onClick={() => setVariantDialog(null)}>
                  Cancel
                </Button>
              </div>
            </form>
          )}

          <StrategyConfigBar
            advancedMode={advancedMode}
            showAutoSetup={showAutoSetup}
            onToggleAutoSetup={() => setShowAutoSetup((v) => !v)}
            sequencedCount={sequencedCount}
            remainingLeafCount={remainingLeafCount}
            isAutoRunning={isAutoRunning}
            recordedStepsCount={activeSteps.length}
            autoGranularity={autoGranularity}
            onChangeAutoGranularity={setAutoGranularity}
            strategy={result.settings.sequence_strategy ?? 'auto'}
            categoryProfile={result.settings.category_profile ?? 'generic'}
            fastenerOrder={result.settings.fastener_order ?? 'after_host'}
            selectedStrategy={selectedStrategy}
            strategyScores={strategyScores}
            lineAxis={result.settings.line_axis ?? null}
            exposureBandMargin={result.settings.exposure_band_margin ?? 0.25}
            fastenerSuggestions={fastenerSuggestions}
            onOpenBomRoles={onOpenBomRoles}
            onChangeStrategy={(s) => onUpdateSettings({ sequence_strategy: s })}
            onChangeCategoryProfile={(p) => onUpdateSettings({ category_profile: p })}
            onChangeFastenerOrder={(f) => onUpdateSettings({ fastener_order: f })}
            onChangeLineAxis={(ax) => onUpdateSettings({ line_axis: ax })}
            onChangeExposureBandMargin={(m) => onUpdateSettings({ exposure_band_margin: m })}
            onAutoRecord={onAutoRecord}
            onStopUseBestAutoRecord={
              autoRecordJob?.job_id
                ? () => {
                    fetch(`/api/jobs/${autoRecordJob.job_id}/stop-use-best`, { method: 'POST' }).catch(() => {});
                  }
                : undefined
            }
            onGroupFastener={onGroupFastener}
            onPreviewCluster={onPreviewCluster}
            onWatchPlayback={onWatchPlayback}
          />
        </div>
      )}

      {tab === 'steps' && result.sequence_match_report && (
        <div className="px-3 py-1.5 border-b border-blue-200 bg-blue-50/70 text-[11px] text-[#0B2A4A] flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
          <span className="font-semibold">
            Carry-over match: {result.sequence_match_report.matched_count} matched
          </span>
          {result.sequence_match_report.new_parts.length > 0 && (
            <span className="text-blue-700 font-medium">
              +{result.sequence_match_report.new_parts.length} new part(s)
            </span>
          )}
          {result.sequence_match_report.missing_parts.length > 0 && (
            <span className="text-amber-800 font-medium">
              −{result.sequence_match_report.missing_parts.length} missing part(s)
            </span>
          )}
        </div>
      )}

      {tab === 'steps' &&
        (result.settings.solver_rule_version ?? 2) < 3 &&
        (result.settings.joints?.length ?? 0) === 0 && (
          <div className="px-3 py-2 border-b border-amber-200 bg-amber-50 flex flex-wrap items-center justify-between gap-2 text-[11px] text-amber-900">
            <span>
              Legacy validation rules skip joint and tool-access checks. Enabling current rules will not guess or add joints.
            </span>
            <button
              type="button"
              onClick={onUpgradeValidationRules}
              className="px-2 py-1 rounded border border-amber-400 bg-white font-semibold hover:bg-amber-100"
            >
              Enable v3 validation
            </button>
          </div>
        )}

      <div className="flex-1 min-h-0 overflow-auto">
        {tab === 'steps' ? (
          <StepListEditor
            advancedMode={advancedMode}
            steps={activeSteps}
            activeStepIdx={buildPlaybackMode ? (playbackCounterInfo?.stepIdx ?? 0) : activeStepIdx}
            canUndo={canUndo}
            canRedo={canRedo}
            validating={validatingSeq}
            autoFixing={autoFixing}
            validationNote={validationNote}
            actionWarnings={autoRecordWarnings}
            diagnostics={sequenceDiagnostics}
            strategy={result.settings.sequence_strategy ?? 'auto'}
            onChangeStrategy={(s) => onUpdateSettings({ sequence_strategy: s })}
            reachableNextCount={reachableNextCount}
            hasRecordedSteps={sequenceSource === 'recorded' && recordedSteps.length > 0}
            autoRecordRunning={isAutoRunning}
            onResetToAuto={onResetToAuto}
            onRerunSelectedSteps={onRerunSelectedSteps}
            onUndo={onUndo}
            onRedo={onRedo}
            onOpenReviewStage={onOpenReviewStage}
            recordMode={recordMode}
            onEnterRecordMode={onTogglePickMode}
            onStartNewStep={onStartNewStep}
            onRequestClearSequence={onRequestClearSequence}
            onSelectStep={onSelectStep}
            onHoverPart={onHoverPart}
            onSelectPart={onSelectPart}
            onFitSelected={onFitSelected}
            locateUnitId={locateUnitId}
            locatedLeafIds={locatedLeafIds}
            partThumbnails={partThumbnails}
            leafMeshIdByLeafId={leafMeshIdByLeafId}
            onMovePart={onMovePart}
            onReorderStep={onReorderStep}
            onSplitStep={onSplitStep}
            onMergeNext={onMergeNext}
            onToggleLock={onToggleLock}
            onRemovePart={onRemovePart}
          />
        ) : tab === 'tree' ? (
          <AssemblyTree
            tree={result.tree}
            hoveredId={hoveredId}
            selectedId={selectedId}
            locatedLeafIds={locatedLeafIds}
            sequencedLeafIds={sequencedLeafIds}
            partThumbnails={partThumbnails}
            leafMeshIdByLeafId={leafMeshIdByLeafId}
            onHover={onHoverPart}
            onSelect={(id) => {
              onSetSelectedId(id);
              onSelectPart(id);
            }}
            onAddNode={(node) => onInsertNode(node, activeStepIdx ?? 0)}
          />
        ) : (
          <div className="p-2">
            <MountingTreeTab
              mountingTree={result.mounting_tree ?? null}
              isGenerating={isAutoRunning}
              onGenerate={() => onAutoRecord('full', autoGranularity)}
            />
          </div>
        )}
      </div>
    </div>
  );
};
