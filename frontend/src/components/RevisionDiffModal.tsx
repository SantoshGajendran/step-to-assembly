import React, { useEffect, useState } from 'react';
import { ArrowRightLeft, CheckCircle2, GitCompare, Loader2, PlusCircle, Sparkles } from 'lucide-react';
import type { ImportResult, ProjectSummary, SequenceMatchReport } from '../types';
import { pluralize } from '../utils/format';
import { Button, ModalShell, Select } from './ui';

interface RevisionDiffData {
  report: SequenceMatchReport;
  affected_steps: number[];
  source_assembly_name: string;
  source_step_count: number;
  matched_step_count: number;
  carried_item_count: number;
}

export const RevisionDiffModal: React.FC<{
  targetHash: string;
  targetAssemblyName: string;
  recentProjects: ProjectSummary[];
  initialSourceHash?: string;
  onLoadingChange?: (detail: string | null) => void;
  onApplied: (newResult: ImportResult, opts: { autoPlaceNew: boolean; summary: string }) => void;
  onClose: () => void;
}> = ({
  targetHash,
  targetAssemblyName,
  recentProjects,
  initialSourceHash = '',
  onLoadingChange,
  onApplied,
  onClose,
}) => {
  const candidates = recentProjects.filter((rp) => rp.file_hash !== targetHash);
  const [sourceHash, setSourceHash] = useState(
    initialSourceHash || candidates[0]?.file_hash || ''
  );
  const [diff, setDiff] = useState<RevisionDiffData | null>(null);
  const [loadingDiff, setLoadingDiff] = useState(false);
  const [applying, setApplying] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    onLoadingChange?.(
      loadingDiff ? 'Comparing project versions' : applying ? 'Copying steps to current project' : null
    );
    return () => onLoadingChange?.(null);
  }, [applying, loadingDiff, onLoadingChange]);

  useEffect(() => {
    if (!sourceHash) {
      setDiff(null);
      setLoadingDiff(false);
      return;
    }
    let cancelled = false;
    setLoadingDiff(true);
    setErrorMsg(null);
    fetch(`/api/project/${targetHash}/revision-diff`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_hash: sourceHash }),
    })
      .then(async (r) => {
        if (!r.ok) {
          const d = await r.json().catch(() => ({}));
          throw new Error(d.detail || `Comparison failed (HTTP ${r.status}).`);
        }
        return r.json();
      })
      .then((data: RevisionDiffData) => {
        if (!cancelled) setDiff(data);
      })
      .catch((err) => {
        if (!cancelled) setErrorMsg(err instanceof Error ? err.message : 'Could not compare versions.');
      })
      .finally(() => {
        if (!cancelled) setLoadingDiff(false);
      });
    return () => {
      cancelled = true;
    };
  }, [targetHash, sourceHash]);

  const applyCarryover = async (autoPlaceNew: boolean) => {
    if (!sourceHash) return;
    setApplying(true);
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/project/${targetHash}/revision-carryover`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source_hash: sourceHash }),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || `Copy failed (HTTP ${res.status}).`);
      }
      const data = await res.json();
      const matchedCount = data.report?.matched_count ?? 0;
      const newCount = data.report?.new_parts?.length ?? 0;
      onApplied(data.result, {
        autoPlaceNew,
        summary: autoPlaceNew
          ? `Copied ${pluralize(matchedCount, 'part')} & queued ${pluralize(newCount, 'new part')}`
          : `Copied ${pluralize(matchedCount, 'part')} from ${diff?.source_assembly_name || 'previous version'}`,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Copy failed.');
    } finally {
      setApplying(false);
    }
  };

  return (
    <ModalShell
      title="Compare versions"
      icon={<GitCompare size={16} className="text-[var(--color-accent)]" aria-hidden="true" />}
      onClose={onClose}
      closeLabel="Close compare versions dialog"
      maxWidthClass="max-w-xl"
      bodyClassName="p-4 sm:p-5 overflow-y-auto flex-1 text-xs space-y-3.5"
      testId="revision-diff-modal"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="secondary"
            disabled={!sourceHash || applying || loadingDiff}
            loading={applying}
            leftIcon={<CheckCircle2 size={13} aria-hidden="true" />}
            onClick={() => void applyCarryover(false)}
          >
            Copy steps
          </Button>
          {diff && diff.report.new_parts.length > 0 && (
            <Button
              variant="primary"
              disabled={!sourceHash || applying || loadingDiff}
              loading={applying}
              leftIcon={<Sparkles size={13} aria-hidden="true" />}
              onClick={() => void applyCarryover(true)}
            >
              Copy &amp; add new parts
            </Button>
          )}
        </>
      }
    >
      <div className="bg-[var(--color-surface-subtle)] border border-[var(--color-border)] rounded-lg p-3 flex items-center justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-[10px] font-bold uppercase text-[var(--color-text-subtle)] mb-1">
            Previous version
          </div>
          <Select
            value={sourceHash}
            onChange={(e) => setSourceHash(e.target.value)}
            aria-label="Previous version project"
            className="w-full font-semibold text-[var(--color-brand)]"
          >
            {candidates.length === 0 && (
              <option value="">No other saved projects available</option>
            )}
            {candidates.map((rp) => (
              <option key={rp.file_hash} value={rp.file_hash}>
                {rp.assembly_name} (
                {rp.recorded_step_count > 0
                  ? `${pluralize(rp.recorded_step_count, 'saved step')}`
                  : `${pluralize(rp.step_count, 'auto step')}`}
                )
              </option>
            ))}
          </Select>
        </div>
        <ArrowRightLeft size={16} className="text-[var(--color-text-subtle)] shrink-0 mt-4" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <div className="text-[10px] font-bold uppercase text-[var(--color-text-subtle)] mb-1">
            Current project
          </div>
          <div className="px-2.5 py-1.5 rounded-lg bg-[var(--color-surface)] border border-[var(--color-border)] font-bold text-[var(--color-brand)] truncate">
            {targetAssemblyName}
          </div>
        </div>
      </div>

      {errorMsg && (
        <div className="p-2.5 rounded-lg border border-[var(--color-danger-border)] bg-[var(--color-danger-soft)] text-[var(--color-danger)] font-semibold">
          {errorMsg}
        </div>
      )}

      {loadingDiff && (
        <div className="py-8 flex items-center justify-center gap-2 text-[var(--color-text-subtle)]">
          <Loader2 size={16} className="animate-spin" aria-hidden="true" />
          <span>Comparing projects...</span>
        </div>
      )}

      {diff && !loadingDiff && (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2">
            <div className="p-2.5 rounded-lg border border-[var(--color-success-border)] bg-[var(--color-success-soft)]">
              <div className="text-[10px] font-semibold text-[var(--color-success-text)]">Matched</div>
              <div className="text-lg font-bold text-[var(--color-brand)]">{diff.report.matched_count}</div>
              <div className="text-[10px] text-[var(--color-success-text)]">
                {diff.matched_step_count}/{diff.source_step_count} steps kept
              </div>
            </div>
            <div className="p-2.5 rounded-lg border border-[var(--color-warning-border)] bg-[var(--color-warning-soft)]">
              <div className="text-[10px] font-semibold text-[var(--color-warning-text)]">Removed</div>
              <div className="text-lg font-bold text-[var(--color-brand)]">{diff.report.missing_parts.length}</div>
              <div className="text-[10px] text-[var(--color-warning-text)]">Will be skipped</div>
            </div>
            <div className="p-2.5 rounded-lg border border-[var(--color-info-border)] bg-[var(--color-info-soft)]">
              <div className="text-[10px] font-semibold text-[var(--color-accent-hover)]">Added</div>
              <div className="text-lg font-bold text-[var(--color-brand)]">{diff.report.new_parts.length}</div>
              <div className="text-[10px] text-[var(--color-accent-hover)]">
                {diff.carried_item_count} numbers kept
              </div>
            </div>
          </div>

          {diff.report.new_parts.length > 0 && (
            <div className="border border-[var(--color-info-border)] rounded-lg p-2.5 bg-[var(--color-info-soft)]">
              <div className="font-semibold text-[var(--color-brand)] mb-1 flex items-center gap-1">
                <PlusCircle size={12} className="text-[var(--color-accent)]" aria-hidden="true" />
                Added parts ({diff.report.new_parts.length})
              </div>
              <div className="max-h-24 overflow-auto text-[11px] text-[var(--color-text-muted)] space-y-0.5">
                {diff.report.new_parts.slice(0, 20).map((np, i) => (
                  <div key={`new-${i}`} className="truncate">{np}</div>
                ))}
                {diff.report.new_parts.length > 20 && (
                  <div className="text-[var(--color-text-subtle)]">
                    +{diff.report.new_parts.length - 20} more
                  </div>
                )}
              </div>
            </div>
          )}

          {diff.report.missing_parts.length > 0 && (
            <div className="border border-[var(--color-warning-border)] rounded-lg p-2.5 bg-[var(--color-warning-soft)]">
              <div className="font-semibold text-[var(--color-brand)] mb-1">
                Removed parts ({diff.report.missing_parts.length})
              </div>
              <div className="max-h-24 overflow-auto text-[11px] text-[var(--color-warning-text)] space-y-0.5">
                {diff.report.missing_parts.slice(0, 20).map((mp, i) => (
                  <div key={`miss-${i}`} className="truncate">{mp}</div>
                ))}
                {diff.report.missing_parts.length > 20 && (
                  <div className="text-[var(--color-text-subtle)]">
                    +{diff.report.missing_parts.length - 20} more
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </ModalShell>
  );
};
