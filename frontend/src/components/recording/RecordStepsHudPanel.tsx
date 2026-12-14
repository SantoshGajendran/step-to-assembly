import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Plus } from 'lucide-react';
import type {
  AssemblyNode,
  AssemblyStep,
  MountingTree,
  SequenceDiagnosticIssue,
} from '../../types';
import { StepListEditor } from '../StepEditorPanel';
import { MountingTreeTab } from './MountingTreeTab';
import { PartsTreeTab } from './PartsTreeTab';

interface RecordStepsHudPanelProps {
  rootTree: AssemblyNode;
  mountingTree?: MountingTree | null;
  totalLeafCount: number;
  suppressedLeafIds?: Set<string>;
  recordedSteps: AssemblyStep[];
  activeStepIdx: number;
  diagnostics?: SequenceDiagnosticIssue[];
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onOpenReviewStage?: () => void;
  onSelectStep: (idx: number) => void;
  onStartNewStep: () => void;
  onMovePart: (fromIdx: number, unitId: string, toIdx: number) => void;
  onReorderStep: (idx: number, delta: -1 | 1) => void;
  onToggleLock: (idx: number) => void;
  onSplitStep: (idx: number) => void;
  onMergeNext: (idx: number) => void;
  onRemovePart: (stepIdx: number, unitId: string) => void;
  onHoverPart: (leafId: string | null) => void;
  onSelectPart: (leafId: string | null) => void;
  onInsertNode: (node: AssemblyNode, stepIdx: number) => void;
  onHighlightIn3D: (node: AssemblyNode) => void;
}

export const RecordStepsHudPanel: React.FC<RecordStepsHudPanelProps> = ({
  rootTree,
  mountingTree = null,
  totalLeafCount,
  suppressedLeafIds,
  recordedSteps,
  activeStepIdx,
  diagnostics = [],
  locateUnitId,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onOpenReviewStage,
  onSelectStep,
  onStartNewStep,
  onMovePart,
  onReorderStep,
  onToggleLock,
  onSplitStep,
  onMergeNext,
  onRemovePart,
  onHoverPart,
  onSelectPart,
  onInsertNode,
  onHighlightIn3D,
}) => {
  const [recSubTab, setRecSubTab] = useState<'sequence' | 'tree' | 'mounting'>('sequence');
  const [panelCollapsed, setPanelCollapsed] = useState(false);
  const [treeSearch, setTreeSearch] = useState('');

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
  const remainingLeafCount = Math.max(0, activeTotalCount - sequencedLeafIds.size);
  const reviewIssueCount = diagnostics.filter((issue) => issue.severity !== 'info').length;
  const treeLimit = totalLeafCount > 1000 && !treeSearch ? 250 : rootTree.children.length;
  const visibleChildren = rootTree.children.slice(0, treeLimit);

  return (
    <div
      className="w-[340px] max-w-[calc(100vw-2rem)] bg-white/95 backdrop-blur border border-slate-200 rounded-xl shadow-lg flex flex-col overflow-hidden text-xs"
      style={{ maxHeight: panelCollapsed ? 'auto' : 'calc(100vh - 185px)' }}
    >
      <div className="px-2 py-1.5 border-b border-slate-200 flex items-center justify-between gap-1.5 bg-white shrink-0">
        <div className="flex items-center gap-1 min-w-0">
          <button
            type="button"
            onClick={() => setPanelCollapsed((c) => !c)}
            className="p-0.5 rounded hover:bg-slate-100 text-slate-500 shrink-0"
            title={panelCollapsed ? 'Expand steps panel' : 'Collapse steps panel'}
            aria-label={panelCollapsed ? 'Expand steps panel' : 'Collapse steps panel'}
          >
            {panelCollapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
          </button>
          <div className="flex rounded border border-slate-300 overflow-hidden text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => {
                setPanelCollapsed(false);
                setRecSubTab('sequence');
              }}
              className={`px-1.5 py-0.5 ${
                recSubTab === 'sequence' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              Steps ({recordedSteps.length})
            </button>
            <button
              type="button"
              onClick={() => {
                setPanelCollapsed(false);
                setRecSubTab('tree');
              }}
              className={`px-1.5 py-0.5 ${
                recSubTab === 'tree' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              Tree ({remainingLeafCount})
            </button>
            <button
              type="button"
              onClick={() => {
                setPanelCollapsed(false);
                setRecSubTab('mounting');
              }}
              className={`px-1.5 py-0.5 ${
                recSubTab === 'mounting' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              Mounting
            </button>
          </div>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          {onOpenReviewStage && recordedSteps.length > 0 && (
            <button
              type="button"
              onClick={onOpenReviewStage}
              className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${
                reviewIssueCount > 0
                  ? 'border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100'
                  : 'border-slate-300 bg-white text-[#0B2A4A] hover:bg-slate-50'
              }`}
              title="Open Check & Simulate to validate and simulate sequence"
            >
              Review{reviewIssueCount > 0 ? ` (${reviewIssueCount})` : ' →'}
            </button>
          )}
          {recSubTab === 'sequence' && (
            <button
              type="button"
              onClick={() => {
                setPanelCollapsed(false);
                setRecSubTab('sequence');
                onStartNewStep();
              }}
              className="px-1.5 py-0.5 rounded bg-[#3F7CCB] text-white font-semibold text-[10px] flex items-center gap-0.5 shrink-0"
              title="Start new step"
            >
              <Plus size={11} />
              New Step
            </button>
          )}
        </div>
      </div>

      {!panelCollapsed && (
        <div className="flex-1 min-h-0 overflow-auto">
          {recSubTab === 'sequence' ? (
            recordedSteps.length > 0 ? (
              <StepListEditor
                compact
                steps={recordedSteps}
                activeStepIdx={activeStepIdx}
                locateUnitId={locateUnitId}
                locatedLeafIds={locatedLeafIds}
                partThumbnails={partThumbnails}
                leafMeshIdByLeafId={leafMeshIdByLeafId}
                onSelectStep={onSelectStep}
                onMovePart={onMovePart}
                onReorderStep={onReorderStep}
                onToggleLock={onToggleLock}
                onSplitStep={onSplitStep}
                onMergeNext={onMergeNext}
                onRemovePart={onRemovePart}
                onHoverPart={onHoverPart}
                onSelectPart={onSelectPart}
              />
            ) : (
              <div className="p-3 text-center text-[11px] text-slate-500">
                Click parts in the 3D view or use Auto-Record to start building steps.
              </div>
            )
          ) : recSubTab === 'tree' ? (
            <div className="p-2">
              <PartsTreeTab
                rootTree={rootTree}
                visibleChildren={visibleChildren}
                treeLimit={treeLimit}
                treeSearch={treeSearch}
                totalLeafCount={totalLeafCount}
                remainingLeafCount={remainingLeafCount}
                sequencedLeafIds={sequencedLeafIds}
                partThumbnails={partThumbnails}
                leafMeshIdByLeafId={leafMeshIdByLeafId}
                onSearchChange={setTreeSearch}
                onHighlightIn3D={onHighlightIn3D}
                onAddNode={(targetNode) => onInsertNode(targetNode, activeStepIdx)}
              />
            </div>
          ) : (
            <div className="p-2">
              <MountingTreeTab mountingTree={mountingTree} />
            </div>
          )}
        </div>
      )}
    </div>
  );
};
