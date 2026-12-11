import React, { useEffect, useState } from 'react';
import { Crosshair, GitCompare, X } from 'lucide-react';
import type { BuildVariant, VariantCompareResponse } from '../types';

export const CompareBuildsModal: React.FC<{
  fileHash: string;
  variants: BuildVariant[];
  activeVariantId: string | null;
  onActivateVariant: (variantId: string) => void;
  onLocatePart: (unitId: string) => void;
  onClose: () => void;
}> = ({
  fileHash,
  variants,
  activeVariantId,
  onActivateVariant,
  onLocatePart,
  onClose,
}) => {
  const [vidA, setVidA] = useState<string>(variants[0]?.variant_id ?? '');
  const [vidB, setVidB] = useState<string>(
    variants.find((v) => v.variant_id !== variants[0]?.variant_id)?.variant_id ??
      variants[0]?.variant_id ??
      ''
  );
  const [data, setData] = useState<VariantCompareResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!vidA || !vidB) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetch(
      `/api/project/${fileHash}/variants/compare?a=${encodeURIComponent(vidA)}&b=${encodeURIComponent(vidB)}`
    )
      .then(async (r) => {
        if (!r.ok) {
          const payload = await r.json().catch(() => ({}));
          throw new Error(payload.detail || `Comparison failed (HTTP ${r.status})`);
        }
        return r.json();
      })
      .then((res: VariantCompareResponse) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Could not compare variants.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [fileHash, vidA, vidB]);

  const badgeTone = (status?: string) => {
    if (status === 'passed' || status === 'passed_with_unchecked') {
      return 'bg-emerald-50 border-emerald-300 text-emerald-800';
    }
    if (status === 'stale') return 'bg-amber-50 border-amber-300 text-amber-800';
    if (status === 'failed') return 'bg-red-50 border-red-300 text-red-800';
    return 'bg-slate-100 border-slate-300 text-slate-700';
  };

  return (
    <div
      className="fixed inset-0 bg-black/45 flex items-center justify-center z-50"
      onClick={onClose}
    >
      <div
        className="bg-white rounded-xl border border-slate-200 shadow-2xl w-[720px] max-w-[95vw] max-h-[88vh] flex flex-col overflow-hidden text-xs"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-slate-200 bg-slate-50">
          <div className="flex items-center gap-2 font-bold text-sm text-[#0B2A4A]">
            <GitCompare size={16} />
            Compare Build Variants
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close compare builds modal"
            className="p-1 rounded hover:bg-slate-200 text-slate-500"
          >
            <X size={16} />
          </button>
        </div>

        <div className="p-4 space-y-3 overflow-y-auto flex-1">
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="font-semibold text-slate-700 block">Build A</span>
              <select
                value={vidA}
                onChange={(e) => setVidA(e.target.value)}
                aria-label="Select Build A"
                className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white font-semibold text-[#0B2A4A]"
              >
                {variants.map((v) => (
                  <option key={v.variant_id} value={v.variant_id}>
                    {v.name} ({v.steps.length} steps)
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="font-semibold text-slate-700 block">Build B</span>
              <select
                value={vidB}
                onChange={(e) => setVidB(e.target.value)}
                aria-label="Select Build B"
                className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white font-semibold text-[#0B2A4A]"
              >
                {variants.map((v) => (
                  <option key={v.variant_id} value={v.variant_id}>
                    {v.name} ({v.steps.length} steps)
                  </option>
                ))}
              </select>
            </label>
          </div>

          {loading && <div className="text-slate-500 py-4 text-center">Comparing variants...</div>}
          {error && (
            <div className="p-2.5 rounded bg-red-50 border border-red-200 text-red-800 font-semibold">
              {error}
            </div>
          )}

          {data && !loading && (
            <>
              <div className="grid grid-cols-2 gap-3">
                {[data.variant_a, data.variant_b].map((meta) => (
                  <div
                    key={meta.variant_id}
                    className={`p-3 rounded-lg border space-y-1.5 ${
                      meta.variant_id === activeVariantId
                        ? 'border-[#0B2A4A] bg-blue-50/40'
                        : 'border-slate-200 bg-slate-50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-[#0B2A4A] truncate">{meta.name}</span>
                      {meta.variant_id !== activeVariantId ? (
                        <button
                          type="button"
                          onClick={() => {
                            onActivateVariant(meta.variant_id);
                            onClose();
                          }}
                          className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white text-[11px] font-semibold"
                        >
                          Switch to
                        </button>
                      ) : (
                        <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[11px] font-semibold">
                          Active
                        </span>
                      )}
                    </div>
                    <div className="grid grid-cols-2 gap-1 text-[11px] text-slate-700">
                      <div>Strategy: <strong>{meta.strategy_used}</strong></div>
                      <div>Conformance: <strong>{meta.strategy_conformance}</strong></div>
                      <div>Steps: <strong>{meta.step_count}</strong></div>
                      <div>Leaves: <strong>{meta.covered_leaves}</strong></div>
                      <div>Unresolved: <strong>{meta.unresolved_count}</strong></div>
                      <div>
                        <span
                          className={`inline-block px-1.5 py-0.5 rounded border text-[11px] font-semibold ${badgeTone(
                            meta.sim_badge?.status
                          )}`}
                        >
                          {meta.sim_badge?.label || 'Not simulated'}
                        </span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              <div className="p-2.5 rounded-lg bg-[#FBF3D5] border border-[#0B2A4A]/20 flex flex-wrap items-center justify-between gap-3 text-[11px] font-semibold text-[#0B2A4A]">
                <span>
                  Order Diff (Kendall-tau): {data.kendall_tau_distance} / {data.kendall_tau_pairs} inversions (
                  {(data.kendall_tau_normalized * 100).toFixed(1)}%)
                </span>
                <span>
                  Step Delta (B - A): {data.step_count_delta >= 0 ? `+${data.step_count_delta}` : data.step_count_delta}
                </span>
                <span>Moved Parts: {data.moved_parts.length}</span>
                <span>Direction Diffs: {data.direction_diffs.length}</span>
              </div>

              <div className="space-y-1.5">
                <div className="font-semibold text-[#0B2A4A]">
                  Moved / Added / Removed Parts ({data.moved_parts.length})
                </div>
                {data.moved_parts.length === 0 ? (
                  <div className="text-slate-500 text-[11px]">No parts changed step position between these builds.</div>
                ) : (
                  <div className="max-h-44 overflow-auto border border-slate-200 rounded">
                    <table className="w-full text-[11px]">
                      <thead className="bg-slate-100 text-slate-700">
                        <tr>
                          <th className="p-1.5 text-left">Part No</th>
                          <th className="p-1.5 text-left">Build A Step</th>
                          <th className="p-1.5 text-left">Build B Step</th>
                          <th className="p-1.5 text-right">3D</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.moved_parts.map((mp) => (
                          <tr key={mp.unit_id} className="border-t border-slate-100 hover:bg-slate-50">
                            <td className="p-1.5 font-medium text-[#0B2A4A]">{mp.part_no}</td>
                            <td className="p-1.5">{mp.from_step !== null ? `Step ${mp.from_step}` : '—'}</td>
                            <td className="p-1.5">{mp.to_step !== null ? `Step ${mp.to_step}` : '—'}</td>
                            <td className="p-1.5 text-right">
                              <button
                                type="button"
                                onClick={() => onLocatePart(mp.unit_id)}
                                className="px-2 py-0.5 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] font-semibold inline-flex items-center gap-1"
                              >
                                <Crosshair size={11} />
                                Locate
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {data.direction_diffs.length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-semibold text-[#0B2A4A]">
                    Removal Direction Differences ({data.direction_diffs.length})
                  </div>
                  <div className="max-h-36 overflow-auto border border-slate-200 rounded">
                    <table className="w-full text-[11px]">
                      <thead className="bg-slate-100 text-slate-700">
                        <tr>
                          <th className="p-1.5 text-left">Part No</th>
                          <th className="p-1.5 text-left">Dir A</th>
                          <th className="p-1.5 text-left">Dir B</th>
                          <th className="p-1.5 text-right">3D</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.direction_diffs.map((dd) => (
                          <tr key={dd.unit_id} className="border-t border-slate-100 hover:bg-slate-50">
                            <td className="p-1.5 font-medium text-[#0B2A4A]">{dd.part_no}</td>
                            <td className="p-1.5 font-mono">[{dd.dir_a.join(', ')}]</td>
                            <td className="p-1.5 font-mono">[{dd.dir_b.join(', ')}]</td>
                            <td className="p-1.5 text-right">
                              <button
                                type="button"
                                onClick={() => onLocatePart(dd.unit_id)}
                                className="px-2 py-0.5 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] font-semibold inline-flex items-center gap-1"
                              >
                                <Crosshair size={11} />
                                Locate
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
