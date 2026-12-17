import React, { useState } from 'react';
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, GitCompare } from 'lucide-react';
import type {
  AssemblyNode,
  ImportResult,
  JointSpec,
  ProjectSettings,
  SubassemblySpec,
  UpAxisChoice,
} from '../types';
import type { BaseSuggestion } from './recording/BaseAxisBanner';
import { BaseAxisBanner } from './recording/BaseAxisBanner';
import { SubassemblyPanel } from './SubassemblyPanel';

export type SetupPanelTab = 'orientation' | 'qa' | 'subassemblies' | 'parts' | 'joints' | 'revision' | null;

interface ChecklistRowProps {
  title: string;
  summary: string;
  statusLabel: string;
  statusTone?: 'default' | 'complete' | 'attention';
  isOpen: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}

const SetupChecklistSection: React.FC<ChecklistRowProps> = ({
  title,
  summary,
  statusLabel,
  statusTone = 'default',
  isOpen,
  onToggle,
  children,
}) => (
  <section className={`setup-checklist-card ${isOpen ? 'is-open' : ''}`}>
    <button
      type="button"
      className="setup-checklist-trigger"
      aria-expanded={isOpen}
      onClick={onToggle}
    >
      <span className="text-slate-400 shrink-0 mt-0.5">
        {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
      </span>
      <span className="min-w-0 flex-1 text-left">
        <span className="block text-[12px] font-bold text-[#0B2A4A] truncate">{title}</span>
        <span className="block text-[11px] text-slate-500 truncate mt-0.5">{summary}</span>
      </span>
      <span className={`stage-status-chip shrink-0 ${statusTone === 'default' ? '' : statusTone}`}>
        {statusLabel}
      </span>
    </button>
    {isOpen && <div className="setup-checklist-body">{children}</div>}
  </section>
);

export interface SetupStagePanelProps {
  result: ImportResult;
  setupPanelTab: SetupPanelTab;
  onChangeTab: (tab: SetupPanelTab) => void;
  baseSuggestion: BaseSuggestion | null;
  setupJoints: JointSpec[];
  allLeaves: AssemblyNode[];
  qaWarningCount: number;
  activeSub: SubassemblySpec | null;
  explodeFactor: number;
  hardwareClusters: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  otherProjectsCount: number;
  onConfirmJointGroup: (groupKey: string, confirmed: boolean) => void;
  onConfirmBaseAndAxis: (axis: UpAxisChoice) => Promise<void>;
  onConfirmSuggestedBase: () => void;
  onOpenBomMetaModal: () => void;
  onOpenSettings: (section?: 'document' | 'assembly' | 'sequence' | 'advanced') => void;
  onOpenReviewStage: () => void;
  onOpenRevDiffModal: () => void;
  onUpdateSettings: (patch: Partial<ProjectSettings>) => void;
  onFocusLeaf: (leafId: string) => void;
  onSetSaveMsg: (msg: string) => void;
  onSelectSubassembly: (sub: SubassemblySpec | null) => void;
  onExplodeChange: (val: number) => void;
  onSetSubCamera: (subKey: string) => void;
  onClearSubCamera: (subKey: string) => void;
  onFlattenSub: (subKey: string) => Promise<void>;
  onGroupCluster: (partNo: string, leafIds: string[]) => Promise<void>;
}

export const SetupStagePanel: React.FC<SetupStagePanelProps> = ({
  result,
  setupPanelTab,
  onChangeTab,
  baseSuggestion,
  setupJoints,
  allLeaves,
  qaWarningCount,
  activeSub,
  explodeFactor,
  hardwareClusters,
  otherProjectsCount,
  onConfirmJointGroup,
  onConfirmBaseAndAxis,
  onConfirmSuggestedBase,
  onOpenBomMetaModal,
  onOpenSettings,
  onOpenReviewStage,
  onOpenRevDiffModal,
  onUpdateSettings,
  onFocusLeaf,
  onSetSaveMsg,
  onSelectSubassembly,
  onExplodeChange,
  onSetSubCamera,
  onClearSubCamera,
  onFlattenSub,
  onGroupCluster,
}) => {
  const [unnamedRenameId, setUnnamedRenameId] = useState<string | null>(null);
  const [unnamedRenameText, setUnnamedRenameText] = useState('');

  const suppressedLeafIds = result.settings.suppressed_leaf_ids ?? [];
  const ignoredQaKeys = result.settings.ignored_qa_keys ?? [];
  const unconfirmedJointsCount = setupJoints.filter((joint) => !joint.confirmed).length;

  const focusNamedIssue = (firstName: string) => {
    const idMatch = firstName.match(/\(([^)]+)\)\s*$/)?.[1];
    const bareName = firstName.replace(/\s*\([^)]+\)\s*$/, '').trim();
    const leaf = allLeaves.find(
      (l) =>
        (idMatch && l.id === idMatch) ||
        l.part_no === bareName ||
        l.step_name === bareName
    );
    if (leaf) onFocusLeaf(leaf.id);
  };

  const roleOverridesCount = Object.keys(result.settings.role_overrides ?? {}).length;
  const confirmedJointsCount = setupJoints.filter((joint) => joint.confirmed).length;
  const toggleSection = (section: Exclude<SetupPanelTab, null>) =>
    onChangeTab(setupPanelTab === section ? null : section);

  return (
    <div className="stage-panel-content flex-1 overflow-auto space-y-2">
      <p className="text-[11px] leading-relaxed text-slate-500 px-0.5">
        Check CAD orientation, model warnings, subassemblies, part roles, and joints in order.
      </p>

      <SetupChecklistSection
        title="Orientation & Base"
        summary={`Base: ${result.settings.anchor_part_no || baseSuggestion?.part_no || 'Needs confirmation'} · Up: ${result.settings.up_axis}`}
        statusLabel={result.settings.anchor_unit_id ? 'Confirmed' : baseSuggestion ? 'Suggested' : 'Needs setup'}
        statusTone={result.settings.anchor_unit_id ? 'complete' : 'attention'}
        isOpen={setupPanelTab === 'orientation'}
        onToggle={() => toggleSection('orientation')}
      >
        <div className="space-y-2.5">
          <BaseAxisBanner
            anchorConfirmed={Boolean(result.settings.anchor_unit_id)}
            baseSuggestion={baseSuggestion}
            upAxis={result.settings.up_axis}
            upAxisSuggested={result.settings.up_axis_suggested ?? null}
            onConfirmBaseAndAxis={onConfirmBaseAndAxis}
            onConfirmBase={onConfirmSuggestedBase}
          />
          <button
            type="button"
            onClick={() => onOpenSettings('assembly')}
            className="stage-secondary-action"
          >
            Edit orientation settings
          </button>
        </div>
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Model QA Checks"
        summary={
          (qaWarningCount > 0 ? `${qaWarningCount} item(s) need attention` : 'No active model QA warnings') +
          (suppressedLeafIds.length > 0 ? ` · ${suppressedLeafIds.length} suppressed` : '')
        }
        statusLabel={qaWarningCount > 0 ? `${qaWarningCount} open` : 'Clean'}
        statusTone={qaWarningCount > 0 ? 'attention' : 'complete'}
        isOpen={setupPanelTab === 'qa'}
        onToggle={() => toggleSection('qa')}
      >
        <div className="space-y-2 text-xs">
          <p className="text-[11px] leading-relaxed text-slate-600">
            Inspect duplicates, unnamed parts, zero-volume geometry, and isolated parts before building steps.
          </p>
          {suppressedLeafIds.length > 0 && (
            <div className="flex items-center justify-between bg-amber-50 rounded-lg px-2.5 py-2 border border-amber-300 text-[11px]">
              <span className="font-semibold text-amber-900">
                {suppressedLeafIds.length} duplicate leaf(s) suppressed
              </span>
              <button
                type="button"
                onClick={() => onUpdateSettings({ suppressed_leaf_ids: [] })}
                className="font-semibold text-[#3F7CCB] hover:underline"
              >
                Restore All
              </button>
            </div>
          )}

          {result.checks.duplicates
            .filter((d) => !ignoredQaKeys.includes(`dup:${d.part_no}`))
            .map((d, i) => (
              <div key={`dup-${i}`} className="bg-slate-50 rounded-lg p-2 border border-amber-200 space-y-1.5 text-[11px]">
                <div
                  className="cursor-pointer hover:underline font-medium text-[#0B2A4A]"
                  onClick={() => {
                    const targetId = d.duplicate_pairs[0]?.[0] ?? null;
                    if (targetId) onFocusLeaf(targetId);
                  }}
                  title="Click to zoom to duplicate instance in 3D"
                >
                  • {d.message}
                </div>
                <div className="flex items-center gap-1.5">
                  {d.duplicate_pairs.length > 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        const dupLeaves = d.duplicate_pairs.map((pair) => pair[1]);
                        onUpdateSettings({
                          suppressed_leaf_ids: Array.from(new Set([...suppressedLeafIds, ...dupLeaves])),
                        });
                      }}
                      className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
                    >
                      Suppress Dup
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, `dup:${d.part_no}`] })
                    }
                    className="px-2 py-0.5 rounded border border-slate-300 bg-white text-slate-600"
                  >
                    Ignore
                  </button>
                </div>
              </div>
            ))}

          {result.checks.unnamed_parts.length > 0 && !ignoredQaKeys.includes('unnamed') && (
            <div className="bg-slate-50 rounded-lg p-2 border border-amber-200 space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  className="text-left hover:underline font-medium text-[#0B2A4A]"
                  onClick={() => onFocusLeaf(result.checks.unnamed_parts[0])}
                >
                  • Unnamed parts ({result.checks.unnamed_parts.length})
                </button>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      const targetId = result.checks.unnamed_parts[0];
                      onFocusLeaf(targetId);
                      setUnnamedRenameId(targetId);
                      setUnnamedRenameText(result.settings.part_no_overrides?.[targetId] ?? '');
                    }}
                    className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
                  >
                    Rename
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'unnamed'] })}
                    className="text-slate-500 hover:underline"
                  >
                    Ignore
                  </button>
                </div>
              </div>
              {unnamedRenameId && result.checks.unnamed_parts.includes(unnamedRenameId) && (
                <div className="flex items-center gap-1.5 pt-1">
                  <input
                    type="text"
                    value={unnamedRenameText}
                    onChange={(e) => setUnnamedRenameText(e.target.value)}
                    placeholder="Enter part number override…"
                    className="flex-1 px-2 py-1 border border-slate-300 rounded bg-white text-[11px]"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      const trimmed = unnamedRenameText.trim();
                      if (!trimmed) return;
                      onUpdateSettings({
                        part_no_overrides: {
                          ...(result.settings.part_no_overrides ?? {}),
                          [unnamedRenameId]: trimmed,
                        },
                      });
                      setUnnamedRenameId(null);
                      setUnnamedRenameText('');
                      onSetSaveMsg(`Renamed part to ${trimmed}`);
                    }}
                    className="px-2 py-1 rounded bg-[#3F7CCB] text-white font-semibold"
                  >
                    Save
                  </button>
                </div>
              )}
            </div>
          )}

          {result.checks.zero_volume_parts.length > 0 && !ignoredQaKeys.includes('zero_vol') && (
            <div className="flex items-center justify-between gap-2 bg-slate-50 rounded-lg p-2 border border-amber-200 text-[11px]">
              <button
                type="button"
                onClick={() => focusNamedIssue(result.checks.zero_volume_parts[0])}
                className="text-left hover:underline text-[#0B2A4A]"
                title="Click to focus zero-volume part in 3D"
              >
                • Zero-volume: {result.checks.zero_volume_parts.slice(0, 6).join(', ')}
              </button>
              <button
                type="button"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'zero_vol'] })}
                className="text-slate-500 hover:underline shrink-0"
              >
                Ignore
              </button>
            </div>
          )}

          {result.checks.no_contact_parts.length > 0 && !ignoredQaKeys.includes('no_contact') && (
            <div className="flex items-center justify-between gap-2 bg-slate-50 rounded-lg p-2 border border-amber-200 text-[11px]">
              <button
                type="button"
                onClick={() => focusNamedIssue(result.checks.no_contact_parts[0])}
                className="text-left hover:underline text-[#0B2A4A]"
                title="Click to focus isolated part in 3D"
              >
                • Isolated (no contact): {result.checks.no_contact_parts.slice(0, 6).join(', ')}
              </button>
              <button
                type="button"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'no_contact'] })}
                className="text-slate-500 hover:underline shrink-0"
              >
                Ignore
              </button>
            </div>
          )}

          {(result.checks.geometry_warnings ?? []).length > 0 && !ignoredQaKeys.includes('geometry_warnings') && (
            <div className="flex items-center justify-between gap-2 bg-slate-50 rounded-lg p-2 border border-amber-200 text-[11px]">
              <button
                type="button"
                onClick={() => {
                  const gw = result.checks.geometry_warnings![0];
                  if (gw.node_id) onFocusLeaf(gw.node_id);
                  else focusNamedIssue(gw.part_no);
                }}
                className="text-left hover:underline text-[#0B2A4A]"
                title="Click to focus part with geometry warning in 3D"
              >
                • Geometry ({result.checks.geometry_warnings!.length}):{' '}
                {result.checks.geometry_warnings!.slice(0, 3).map((g) => g.message).join('; ')}
              </button>
              <button
                type="button"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'geometry_warnings'] })}
                className="text-slate-500 hover:underline shrink-0"
              >
                Ignore
              </button>
            </div>
          )}

          {(result.checks.transform_warnings ?? []).length > 0 && !ignoredQaKeys.includes('transform_warnings') && (
            <div className="flex items-center justify-between gap-2 bg-slate-50 rounded-lg p-2 border border-amber-200 text-[11px]">
              <span className="text-left text-[#0B2A4A]">
                • Transform ({result.checks.transform_warnings!.length}):{' '}
                {result.checks.transform_warnings!.slice(0, 3).join('; ')}
              </span>
              <button
                type="button"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'transform_warnings'] })}
                className="text-slate-500 hover:underline shrink-0"
              >
                Ignore
              </button>
            </div>
          )}

          {qaWarningCount === 0 && (
            <div className="stage-empty-state">
              <CheckCircle2 size={18} className="text-emerald-600 mx-auto mb-1" />
              All model quality checks pass.
            </div>
          )}
          {ignoredQaKeys.length > 0 && (
            <button
              type="button"
              onClick={() => onUpdateSettings({ ignored_qa_keys: [] })}
              className="text-[11px] font-semibold text-[#3F7CCB] hover:underline"
            >
              Restore {ignoredQaKeys.length} ignored check(s)
            </button>
          )}
        </div>
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Subassemblies"
        summary={
          result.subassemblies.length > 0
            ? `${result.subassemblies.length} detected subassembly group(s)`
            : 'No subassemblies detected'
        }
        statusLabel={`${result.subassemblies.length}`}
        statusTone="default"
        isOpen={setupPanelTab === 'subassemblies'}
        onToggle={() => toggleSection('subassemblies')}
      >
        <SubassemblyPanel
          subassemblies={result.subassemblies}
          singlePartSubassemblies={result.checks.single_part_subassemblies}
          activeSubassembly={activeSub}
          explodeFactor={explodeFactor}
          subassemblyCameras={result.settings.subassembly_cameras ?? {}}
          hardwareClusters={hardwareClusters}
          onSelectSubassembly={onSelectSubassembly}
          onExplodeChange={onExplodeChange}
          onSetSubCamera={onSetSubCamera}
          onClearSubCamera={onClearSubCamera}
          onFlattenSub={onFlattenSub}
          onGroupCluster={onGroupCluster}
        />
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Parts, Roles & BOM"
        summary={`${roleOverridesCount} role overrides · ${result.top_level_bom.length} BOM items`}
        statusLabel={roleOverridesCount > 0 ? 'Reviewed' : 'Automatic'}
        statusTone="default"
        isOpen={setupPanelTab === 'parts'}
        onToggle={() => toggleSection('parts')}
      >
        <div className="space-y-2.5">
          <button type="button" onClick={onOpenBomMetaModal} className="stage-primary-action">
            Review parts &amp; roles
          </button>
          <p className="text-[11px] leading-relaxed text-slate-500">
            Role changes and part metadata save with this project and flow into sequencing and BOM export.
          </p>
          <button
            type="button"
            onClick={() => onOpenSettings('document')}
            className="text-xs font-semibold text-[#2563a6] hover:underline"
          >
            More project settings
          </button>
        </div>
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Joints & Relationships"
        summary={`${confirmedJointsCount} of ${setupJoints.length} confirmed`}
        statusLabel={unconfirmedJointsCount > 0 ? 'Needs review' : 'Ready'}
        statusTone={unconfirmedJointsCount > 0 ? 'attention' : 'complete'}
        isOpen={setupPanelTab === 'joints'}
        onToggle={() => toggleSection('joints')}
      >
        <div className="space-y-2.5">
          {setupJoints.length > 0 ? (
            <div className="space-y-2">
              {setupJoints.map((joint) => (
                <div key={joint.joint_id} className="stage-status-card">
                  <div className="min-w-0">
                    <strong className="block truncate">
                      {joint.part_no} → {joint.host_part_no}
                    </strong>
                    <span>
                      {joint.kind} · {joint.count} item{joint.count === 1 ? '' : 's'}
                    </span>
                  </div>
                  {joint.confirmed ? (
                    <span className="stage-status-chip complete">Confirmed</span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => onConfirmJointGroup(joint.group_key, true)}
                      className="stage-secondary-action"
                    >
                      Confirm
                    </button>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="stage-empty-state">No joint relationships have been detected for this assembly.</div>
          )}
          <button type="button" onClick={onOpenReviewStage} className="stage-secondary-action">
            Open review checks
          </button>
        </div>
      </SetupChecklistSection>

      {otherProjectsCount > 0 && (
        <SetupChecklistSection
          title="Revision Carry-Over"
          summary={`${otherProjectsCount} other project(s) available to compare`}
          statusLabel="Available"
          statusTone="default"
          isOpen={setupPanelTab === 'revision'}
          onToggle={() => toggleSection('revision')}
        >
          <div className="space-y-2.5">
            <p className="text-[11px] leading-relaxed text-slate-600">
              Compare this assembly with a previous revision and carry over sequence steps and BOM item numbers.
            </p>
            <button
              type="button"
              onClick={onOpenRevDiffModal}
              className="stage-primary-action gap-1.5"
            >
              <GitCompare size={14} />
              Compare &amp; carry over
            </button>
          </div>
        </SetupChecklistSection>
      )}
    </div>
  );
};
