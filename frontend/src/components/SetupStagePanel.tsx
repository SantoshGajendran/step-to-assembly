import React, { useState } from 'react';
import { CheckCircle2, ChevronDown, ChevronRight, GitCompare } from 'lucide-react';
import type {
  AssemblyNode,
  ImportResult,
  JointSpec,
  ProjectSettings,
  SubassemblySpec,
  UpAxisChoice,
} from '../types';
import { pluralize } from '../utils/format';
import type { BaseSuggestion } from './recording/BaseAxisBanner';
import { BaseAxisBanner } from './recording/BaseAxisBanner';
import { SubassemblyPanel } from './SubassemblyPanel';
import { Badge, Button, Input } from './ui';
import type { BadgeTone } from './ui';

export type SetupPanelTab = 'orientation' | 'qa' | 'subassemblies' | 'parts' | 'joints' | 'revision' | null;

interface ChecklistRowProps {
  title: string;
  summary: string;
  statusLabel: string;
  statusTone?: BadgeTone;
  isOpen: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}

const SetupChecklistSection: React.FC<ChecklistRowProps> = ({
  title,
  summary,
  statusLabel,
  statusTone = 'neutral',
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
      <span className="text-[var(--color-text-subtle)] shrink-0 mt-0.5">
        {isOpen ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
      </span>
      <span className="min-w-0 flex-1 text-left">
        <span className="block text-[12px] font-bold text-[var(--color-brand)] truncate">{title}</span>
        <span className="block text-[11px] text-[var(--color-text-subtle)] truncate mt-0.5">{summary}</span>
      </span>
      <Badge tone={statusTone} className="shrink-0">
        {statusLabel}
      </Badge>
    </button>
    {isOpen && <div className="setup-checklist-body">{children}</div>}
  </section>
);

function formatJointKind(kind: string): string {
  return kind.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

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

  const commitUnnamedRename = () => {
    if (!unnamedRenameId) return;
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
  };

  const roleOverridesCount = Object.keys(result.settings.role_overrides ?? {}).length;
  const confirmedJointsCount = setupJoints.filter((joint) => joint.confirmed).length;
  const toggleSection = (section: Exclude<SetupPanelTab, null>) =>
    onChangeTab(setupPanelTab === section ? null : section);

  const jointStatusLabel =
    setupJoints.length === 0 ? 'None' : unconfirmedJointsCount > 0 ? 'Needs review' : 'Confirmed';
  const jointStatusTone: BadgeTone =
    setupJoints.length === 0 ? 'neutral' : unconfirmedJointsCount > 0 ? 'warning' : 'success';

  const zeroVolParts = result.checks.zero_volume_parts;
  const noContactParts = result.checks.no_contact_parts;
  const geomWarnings = result.checks.geometry_warnings ?? [];
  const transformWarnings = result.checks.transform_warnings ?? [];

  return (
    <div className="stage-panel-content flex-1 overflow-auto space-y-2">
      <SetupChecklistSection
        title="Orientation & base"
        summary={
          result.settings.anchor_unit_id
            ? `Base: ${result.settings.anchor_part_no} · Up: ${result.settings.up_axis}`
            : `Up: ${result.settings.up_axis}`
        }
        statusLabel={
          result.settings.anchor_unit_id ? 'Confirmed' : baseSuggestion ? 'Suggested' : 'Needs setup'
        }
        statusTone={result.settings.anchor_unit_id ? 'success' : 'warning'}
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
          <Button
            variant="secondary"
            size="sm"
            onClick={() => onOpenSettings('assembly')}
          >
            More orientation options
          </Button>
        </div>
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Model checks"
        summary={
          (qaWarningCount > 0 ? `${pluralize(qaWarningCount, 'warning')} open` : 'No warnings found') +
          (suppressedLeafIds.length > 0 ? ` · ${suppressedLeafIds.length} hidden` : '')
        }
        statusLabel={qaWarningCount > 0 ? `${qaWarningCount} open` : 'Clean'}
        statusTone={qaWarningCount > 0 ? 'warning' : 'success'}
        isOpen={setupPanelTab === 'qa'}
        onToggle={() => toggleSection('qa')}
      >
        <div className="space-y-2 text-xs">
          {suppressedLeafIds.length > 0 && (
            <div className="flex items-center justify-between bg-[var(--color-warning-soft)] rounded-lg px-2.5 py-2 border border-[var(--color-warning-border)] text-[11px]">
              <span className="font-semibold text-[var(--color-warning-text)]">
                {pluralize(suppressedLeafIds.length, 'duplicate part')} hidden
              </span>
              <button
                type="button"
                onClick={() => onUpdateSettings({ suppressed_leaf_ids: [] })}
                className="font-semibold text-[var(--color-accent-hover)] hover:underline cursor-pointer"
              >
                Restore all
              </button>
            </div>
          )}

          {result.checks.duplicates
            .filter((d) => !ignoredQaKeys.includes(`dup:${d.part_no}`))
            .map((d, i) => (
              <div
                key={`dup-${i}`}
                className="bg-[var(--color-surface-subtle)] rounded-lg p-2.5 border border-[var(--color-warning-border)] space-y-1.5 text-[11px]"
              >
                <button
                  type="button"
                  className="text-left hover:underline font-medium text-[var(--color-brand)] cursor-pointer"
                  onClick={() => {
                    const targetId = d.duplicate_pairs[0]?.[0] ?? null;
                    if (targetId) onFocusLeaf(targetId);
                  }}
                  title="Zoom to duplicate part in 3D"
                >
                  {d.message}
                </button>
                <div className="flex items-center gap-1.5">
                  {d.duplicate_pairs.length > 0 && (
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => {
                        const dupLeaves = d.duplicate_pairs.map((pair) => pair[1]);
                        onUpdateSettings({
                          suppressed_leaf_ids: Array.from(new Set([...suppressedLeafIds, ...dupLeaves])),
                        });
                      }}
                    >
                      Hide duplicate
                    </Button>
                  )}
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() =>
                      onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, `dup:${d.part_no}`] })
                    }
                  >
                    Ignore
                  </Button>
                </div>
              </div>
            ))}

          {result.checks.unnamed_parts.length > 0 && !ignoredQaKeys.includes('unnamed') && (
            <div className="bg-[var(--color-surface-subtle)] rounded-lg p-2.5 border border-[var(--color-warning-border)] space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  className="text-left hover:underline font-medium text-[var(--color-brand)] cursor-pointer"
                  onClick={() => onFocusLeaf(result.checks.unnamed_parts[0])}
                >
                  Unnamed parts ({result.checks.unnamed_parts.length})
                </button>
                <div className="flex items-center gap-1.5 shrink-0">
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => {
                      const targetId = result.checks.unnamed_parts[0];
                      onFocusLeaf(targetId);
                      setUnnamedRenameId(targetId);
                      setUnnamedRenameText(result.settings.part_no_overrides?.[targetId] ?? '');
                    }}
                  >
                    Rename
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'unnamed'] })}
                  >
                    Ignore
                  </Button>
                </div>
              </div>
              {unnamedRenameId && result.checks.unnamed_parts.includes(unnamedRenameId) && (
                <div className="flex items-center gap-1.5 pt-1">
                  <Input
                    value={unnamedRenameText}
                    onChange={(e) => setUnnamedRenameText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') commitUnnamedRename();
                      if (e.key === 'Escape') {
                        setUnnamedRenameId(null);
                        setUnnamedRenameText('');
                      }
                    }}
                    aria-label="New part name"
                    placeholder="Enter part name..."
                    containerClassName="flex-1"
                  />
                  <Button variant="primary" size="sm" onClick={commitUnnamedRename}>
                    Save
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setUnnamedRenameId(null);
                      setUnnamedRenameText('');
                    }}
                  >
                    Cancel
                  </Button>
                </div>
              )}
            </div>
          )}

          {zeroVolParts.length > 0 && !ignoredQaKeys.includes('zero_vol') && (
            <div className="flex items-start justify-between gap-2 bg-[var(--color-surface-subtle)] rounded-lg p-2.5 border border-[var(--color-warning-border)] text-[11px]">
              <button
                type="button"
                onClick={() => focusNamedIssue(zeroVolParts[0])}
                className="text-left hover:underline text-[var(--color-brand)] cursor-pointer"
                title="Focus part in 3D"
              >
                Empty shape ({zeroVolParts.length}): {zeroVolParts.slice(0, 5).join(', ')}
                {zeroVolParts.length > 5 && ` (+${zeroVolParts.length - 5} more)`}
              </button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'zero_vol'] })}
              >
                Ignore
              </Button>
            </div>
          )}

          {noContactParts.length > 0 && !ignoredQaKeys.includes('no_contact') && (
            <div className="flex items-start justify-between gap-2 bg-[var(--color-surface-subtle)] rounded-lg p-2.5 border border-[var(--color-warning-border)] text-[11px]">
              <button
                type="button"
                onClick={() => focusNamedIssue(noContactParts[0])}
                className="text-left hover:underline text-[var(--color-brand)] cursor-pointer"
                title="Focus part in 3D"
              >
                Not touching ({noContactParts.length}): {noContactParts.slice(0, 5).join(', ')}
                {noContactParts.length > 5 && ` (+${noContactParts.length - 5} more)`}
              </button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'no_contact'] })}
              >
                Ignore
              </Button>
            </div>
          )}

          {geomWarnings.length > 0 && !ignoredQaKeys.includes('geometry_warnings') && (
            <div className="flex items-start justify-between gap-2 bg-[var(--color-surface-subtle)] rounded-lg p-2.5 border border-[var(--color-warning-border)] text-[11px]">
              <button
                type="button"
                onClick={() => {
                  const gw = geomWarnings[0];
                  if (gw.node_id) onFocusLeaf(gw.node_id);
                  else focusNamedIssue(gw.part_no);
                }}
                className="text-left hover:underline text-[var(--color-brand)] cursor-pointer"
                title="Focus part with shape warning in 3D"
              >
                Shape warnings ({geomWarnings.length}):{' '}
                {geomWarnings.slice(0, 3).map((g) => g.message).join('; ')}
                {geomWarnings.length > 3 && ` (+${geomWarnings.length - 3} more)`}
              </button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'geometry_warnings'] })}
              >
                Ignore
              </Button>
            </div>
          )}

          {transformWarnings.length > 0 && !ignoredQaKeys.includes('transform_warnings') && (
            <div className="flex items-start justify-between gap-2 bg-[var(--color-surface-subtle)] rounded-lg p-2.5 border border-[var(--color-warning-border)] text-[11px]">
              <span className="text-left text-[var(--color-brand)]">
                Placement warnings ({transformWarnings.length}):{' '}
                {transformWarnings.slice(0, 3).join('; ')}
                {transformWarnings.length > 3 && ` (+${transformWarnings.length - 3} more)`}
              </span>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onUpdateSettings({ ignored_qa_keys: [...ignoredQaKeys, 'transform_warnings'] })}
              >
                Ignore
              </Button>
            </div>
          )}

          {qaWarningCount === 0 && (
            <div className="stage-empty-state">
              <CheckCircle2 size={18} className="text-emerald-600 mx-auto mb-1" aria-hidden="true" />
              All model checks passed.
            </div>
          )}
          {ignoredQaKeys.length > 0 && (
            <button
              type="button"
              onClick={() => onUpdateSettings({ ignored_qa_keys: [] })}
              className="text-[11px] font-semibold text-[var(--color-accent-hover)] hover:underline cursor-pointer"
            >
              Restore {pluralize(ignoredQaKeys.length, 'ignored check')}
            </button>
          )}
        </div>
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Subassemblies"
        summary={
          result.subassemblies.length > 0
            ? pluralize(result.subassemblies.length, 'group')
            : 'None detected'
        }
        statusLabel={`${result.subassemblies.length}`}
        statusTone="neutral"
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
        title="Parts & roles"
        summary={`${pluralize(roleOverridesCount, 'edited role')} · ${pluralize(result.top_level_bom.length, 'item')}`}
        statusLabel={roleOverridesCount > 0 ? 'Edited' : 'Auto'}
        statusTone={roleOverridesCount > 0 ? 'info' : 'neutral'}
        isOpen={setupPanelTab === 'parts'}
        onToggle={() => toggleSection('parts')}
      >
        <div className="space-y-2.5">
          <Button variant="primary" size="sm" onClick={onOpenBomMetaModal}>
            Edit parts &amp; roles
          </Button>
          <p className="text-[11px] leading-relaxed text-[var(--color-text-subtle)]">
            Part roles and details save with this project and appear in your exported instructions.
          </p>
          <button
            type="button"
            onClick={() => onOpenSettings('document')}
            className="text-xs font-semibold text-[var(--color-accent-hover)] hover:underline cursor-pointer"
          >
            Project settings
          </button>
        </div>
      </SetupChecklistSection>

      <SetupChecklistSection
        title="Joints & connections"
        summary={
          setupJoints.length === 0
            ? 'None detected'
            : `${confirmedJointsCount} of ${setupJoints.length} confirmed`
        }
        statusLabel={jointStatusLabel}
        statusTone={jointStatusTone}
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
                      {formatJointKind(joint.kind)} · {pluralize(joint.count, 'item')}
                    </span>
                  </div>
                  {joint.confirmed ? (
                    <Badge tone="success">Confirmed</Badge>
                  ) : (
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Badge tone="warning">Suggested</Badge>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => onConfirmJointGroup(joint.group_key, true)}
                      >
                        Confirm
                      </Button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="stage-empty-state">No connections detected for this model.</div>
          )}
          <Button variant="secondary" size="sm" onClick={onOpenReviewStage}>
            Open verify checks
          </Button>
        </div>
      </SetupChecklistSection>

      {otherProjectsCount > 0 && (
        <SetupChecklistSection
          title="Compare versions"
          summary={`${pluralize(otherProjectsCount, 'other project')} available`}
          statusLabel="Available"
          statusTone="neutral"
          isOpen={setupPanelTab === 'revision'}
          onToggle={() => toggleSection('revision')}
        >
          <div className="space-y-2.5">
            <p className="text-[11px] leading-relaxed text-[var(--color-text-muted)]">
              Copy steps and part numbers from an older version of this project.
            </p>
            <Button
              variant="primary"
              size="sm"
              leftIcon={<GitCompare size={14} aria-hidden="true" />}
              onClick={onOpenRevDiffModal}
            >
              Compare versions
            </Button>
          </div>
        </SetupChecklistSection>
      )}
    </div>
  );
};
