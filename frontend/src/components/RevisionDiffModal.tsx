import React, { useEffect, useState } from 'react';
import { ArrowRightLeft, CheckCircle2, GitCompare, PlusCircle, Sparkles, X } from 'lucide-react';
import type { ImportResult, ProjectSummary, SequenceMatchReport } from '../types';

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
      loadingDiff ? 'Comparing assembly revisions' : applying ? 'Applying revision carryover' : null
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
          throw new Error(d.detail || `Preview failed (HTTP ${r.status}).`);
        }
        return r.json();
      })
      .then((data: RevisionDiffData) => {
        if (!cancelled) setDiff(data);
      })
      .catch((err) => {
        if (!cancelled) setErrorMsg(err instanceof Error ? err.message : 'Could not compute revision diff.');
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
        throw new Error(d.detail || `Revision carryover failed (HTTP ${res.status}).`);
      }
      const data = await res.json();
      const matchedCount = data.report?.matched_count ?? 0;
      const newCount = data.report?.new_parts?.length ?? 0;
      onApplied(data.result, {
        autoPlaceNew,
        summary: autoPlaceNew
          ? `Carried over ${matchedCount} parts & queued Auto-Record for ${newCount} new parts`
          : `Carried over ${matchedCount} parts from ${diff?.source_assembly_name || 'previous rev'}`,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Revision carryover failed.');
    } finally {
      setApplying(false);
    }
  };

  return (
    <div
      className="fixed inset-0 bg-black/45 flex items-center justify-center z-50"
      onClick={onClose}
    >
      <div
        data-testid="revision-diff-modal"
        className="bg-white rounded-xl border border-slate-200 shadow-2xl w-[540px] max-h-[88vh] overflow-y-auto p-5 text-xs space-y-3.5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 pb-2.5">
          <div className="flex items-center gap-2">
            <GitCompare size={16} className="text-[#3F7CCB]" />
            <span className="font-bold text-sm text-[#0B2A4A]">
              Revision Carry-Over &amp; Diff
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-100 text-slate-500"
          >
            <X size={15} />
          </button>
        </div>

        <div className="bg-slate-50 border border-slate-200 rounded-lg p-2.5 flex items-center justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="text-[10px] font-bold uppercase text-slate-500 mb-1">
              Copy sequence &amp; item numbers from (Rev A)
            </div>
            <select
              value={sourceHash}
              onChange={(e) => setSourceHash(e.target.value)}
              aria-label="Source revision project"
              className="w-full border border-slate-300 rounded px-2 py-1.5 bg-white font-semibold text-[#0B2A4A]"
            >
              {candidates.length === 0 && (
                <option value="">No other cached projects available</option>
              )}
              {candidates.map((rp) => (
                <option key={rp.file_hash} value={rp.file_hash}>
                  {rp.assembly_name} ({rp.recorded_step_count > 0 ? `${rp.recorded_step_count} rec` : `${rp.step_count} auto`} steps)
                </option>
              ))}
            </select>
          </div>
          <ArrowRightLeft size={16} className="text-slate-400 shrink-0 mt-4" />
          <div className="min-w-0 flex-1">
            <div className="text-[10px] font-bold uppercase text-slate-500 mb-1">
              Target Assembly (Rev B)
            </div>
            <div className="px-2.5 py-1.5 rounded bg-white border border-slate-200 font-bold text-[#0B2A4A] truncate">
              {targetAssemblyName}
            </div>
          </div>
        </div>

        {errorMsg && (
          <div className="p-2.5 rounded border border-red-300 bg-red-50 text-red-900 font-semibold">
            {errorMsg}
          </div>
        )}

        {diff && !loadingDiff && (
          <div className="space-y-3">
            <div className="grid grid-cols-3 gap-2">
              <div className="p-2.5 rounded-lg border border-emerald-200 bg-emerald-50/70">
                <div className="text-[10px] font-semibold text-emerald-800">Matched Parts</div>
                <div className="text-lg font-bold text-emerald-950">{diff.report.matched_count}</div>
                <div className="text-[10px] text-emerald-700">
                  {diff.matched_step_count}/{diff.source_step_count} steps kept
                </div>
              </div>
              <div className="p-2.5 rounded-lg border border-amber-200 bg-amber-50/70">
                <div className="text-[10px] font-semibold text-amber-800">Missing in Rev B</div>
                <div className="text-lg font-bold text-amber-950">{diff.report.missing_parts.length}</div>
                <div className="text-[10px] text-amber-700">Pruned cleanly</div>
              </div>
              <div className="p-2.5 rounded-lg border border-blue-200 bg-blue-50/70">
                <div className="text-[10px] font-semibold text-blue-800">New in Rev B</div>
                <div className="text-lg font-bold text-blue-950">{diff.report.new_parts.length}</div>
                <div className="text-[10px] text-blue-700">
                  {diff.carried_item_count} item # preserved
                </div>
              </div>
            </div>

            {diff.report.new_parts.length > 0 && (
              <div className="border border-blue-200 rounded-lg p-2 bg-blue-50/40">
                <div className="font-semibold text-[#0B2A4A] mb-1 flex items-center gap-1">
                  <PlusCircle size={12} className="text-[#3F7CCB]" />
                  New Parts ({diff.report.new_parts.length})
                </div>
                <div className="max-h-24 overflow-auto text-[11px] text-slate-700 space-y-0.5">
                  {diff.report.new_parts.slice(0, 20).map((np, i) => (
                    <div key={`new-${i}`} className="truncate">• {np}</div>
                  ))}
                  {diff.report.new_parts.length > 20 && (
                    <div className="text-slate-500">…and {diff.report.new_parts.length - 20} more</div>
                  )}
                </div>
              </div>
            )}

            {diff.report.missing_parts.length > 0 && (
              <div className="border border-amber-200 rounded-lg p-2 bg-amber-50/40">
                <div className="font-semibold text-amber-950 mb-1">
                  Removed Since Rev A ({diff.report.missing_parts.length})
                </div>
                <div className="max-h-24 overflow-auto text-[11px] text-amber-900 space-y-0.5">
                  {diff.report.missing_parts.slice(0, 20).map((mp, i) => (
                    <div key={`miss-${i}`} className="truncate">• {mp}</div>
                  ))}
                  {diff.report.missing_parts.length > 20 && (
                    <div className="text-amber-700">…and {diff.report.missing_parts.length - 20} more</div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-200">
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded border border-slate-300 bg-white hover:bg-slate-50 font-semibold text-slate-700"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={!sourceHash || applying || loadingDiff}
            onClick={() => void applyCarryover(false)}
            className="px-3 py-1.5 rounded border border-[#0B2A4A] bg-white hover:bg-slate-50 text-[#0B2A4A] font-semibold flex items-center gap-1.5 disabled:opacity-45"
          >
            <CheckCircle2 size={13} />
            Apply Carryover
          </button>
          {diff && diff.report.new_parts.length > 0 && (
            <button
              type="button"
              disabled={!sourceHash || applying || loadingDiff}
              onClick={() => void applyCarryover(true)}
              className="px-3 py-1.5 rounded bg-[#3F7CCB] hover:bg-[#356bb3] text-white font-semibold flex items-center gap-1.5 disabled:opacity-45"
            >
              <Sparkles size={13} />
              Apply &amp; Auto-Place New Parts
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
