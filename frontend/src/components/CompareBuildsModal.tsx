import React, { useEffect, useState } from 'react';
import { Crosshair, GitCompare, Loader2 } from 'lucide-react';
import { compareBuildVariants, isAbortError } from '../api';
import type { BuildVariant, VariantCompareResponse } from '../types';
import { Badge, Button, ModalShell, Select } from './ui';
import type { BadgeTone } from './ui';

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

  const sameBuild = Boolean(vidA && vidB && vidA === vidB);

  useEffect(() => {
    if (!vidA || !vidB || sameBuild) {
      setData(null);
      setLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    setError(null);
    compareBuildVariants(fileHash, vidA, vidB, ctrl.signal)
      .then((res) => {
        if (!ctrl.signal.aborted) setData(res);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted && !isAbortError(err)) {
          setError(err instanceof Error ? err.message : 'Could not compare builds.');
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [fileHash, vidA, vidB, sameBuild]);

  const badgeTone = (status?: string): BadgeTone => {
    if (status === 'passed' || status === 'passed_with_unchecked') return 'success';
    if (status === 'stale') return 'warning';
    if (status === 'failed') return 'danger';
    return 'neutral';
  };

  return (
    <ModalShell
      title="Compare builds"
      icon={<GitCompare size={16} className="text-[var(--color-brand)]" aria-hidden="true" />}
      onClose={onClose}
      closeLabel="Close compare builds modal"
      maxWidthClass="max-w-3xl"
      bodyClassName="p-4 space-y-3 overflow-y-auto flex-1 text-xs"
    >
      <div className="grid grid-cols-2 gap-3">
        <label className="space-y-1">
          <span className="font-semibold text-[var(--color-text-muted)] block">Build A</span>
          <Select
            value={vidA}
            onChange={(e) => setVidA(e.target.value)}
            aria-label="Select Build A"
            className="w-full font-semibold text-[var(--color-brand)]"
          >
            {variants.map((v) => (
              <option key={v.variant_id} value={v.variant_id}>
                {v.name} ({v.steps.length} steps)
              </option>
            ))}
          </Select>
        </label>
        <label className="space-y-1">
          <span className="font-semibold text-[var(--color-text-muted)] block">Build B</span>
          <Select
            value={vidB}
            onChange={(e) => setVidB(e.target.value)}
            aria-label="Select Build B"
            className="w-full font-semibold text-[var(--color-brand)]"
          >
            {variants.map((v) => (
              <option key={v.variant_id} value={v.variant_id}>
                {v.name} ({v.steps.length} steps)
              </option>
            ))}
          </Select>
        </label>
      </div>

      {sameBuild && (
        <div className="p-2.5 rounded-lg border border-[var(--color-warning-border)] bg-[var(--color-warning-soft)] text-[var(--color-warning-text)] font-medium">
          Choose two different builds to see what changed.
        </div>
      )}

      {loading && (
        <div className="py-6 flex items-center justify-center gap-2 text-[var(--color-text-subtle)]">
          <Loader2 size={16} className="animate-spin" aria-hidden="true" />
          <span>Comparing builds...</span>
        </div>
      )}

      {error && (
        <div className="p-2.5 rounded-lg bg-[var(--color-danger-soft)] border border-[var(--color-danger-border)] text-[var(--color-danger)] font-semibold">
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
                    ? 'border-[var(--color-brand)] bg-[var(--color-accent-soft)]'
                    : 'border-[var(--color-border)] bg-[var(--color-surface-subtle)]'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-[var(--color-brand)] truncate">{meta.name}</span>
                  {meta.variant_id !== activeVariantId ? (
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => {
                        onActivateVariant(meta.variant_id);
                        onClose();
                      }}
                    >
                      Use build
                    </Button>
                  ) : (
                    <Badge tone="success">Active</Badge>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-1 text-[11px] text-[var(--color-text-muted)]">
                  <div>Order: <strong>{meta.strategy_used}</strong></div>
                  <div>Check: <strong>{meta.strategy_conformance}</strong></div>
                  <div>Steps: <strong>{meta.step_count}</strong></div>
                  <div>Parts: <strong>{meta.covered_leaves}</strong></div>
                  <div>Issues: <strong>{meta.unresolved_count}</strong></div>
                  <div>
                    <Badge tone={badgeTone(meta.sim_badge?.status)}>
                      {meta.sim_badge?.label || 'Not run'}
                    </Badge>
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="p-2.5 rounded-lg bg-[var(--color-warning-soft)] border border-[var(--color-warning-border)] flex flex-wrap items-center justify-between gap-3 text-[11px] font-semibold text-[var(--color-brand)]">
            <span>
              Order changes: {data.kendall_tau_distance} ({(data.kendall_tau_normalized * 100).toFixed(1)}%)
            </span>
            <span>
              Step difference: {data.step_count_delta >= 0 ? `+${data.step_count_delta}` : data.step_count_delta}
            </span>
            <span>Moved parts: {data.moved_parts.length}</span>
            <span>Direction changes: {data.direction_diffs.length}</span>
          </div>

          <div className="space-y-1.5">
            <div className="font-semibold text-[var(--color-brand)]">
              Moved parts ({data.moved_parts.length})
            </div>
            {data.moved_parts.length === 0 ? (
              <div className="text-[var(--color-text-subtle)] text-[11px]">
                No parts changed step position between these builds.
              </div>
            ) : (
              <div className="max-h-44 overflow-auto border border-[var(--color-border)] rounded-lg">
                <table className="w-full text-[11px]">
                  <thead className="bg-[var(--color-surface-subtle)] text-[var(--color-text-muted)]">
                    <tr>
                      <th className="px-2 py-1.5 text-left">Part</th>
                      <th className="px-2 py-1.5 text-left">Build A</th>
                      <th className="px-2 py-1.5 text-left">Build B</th>
                      <th className="px-2 py-1.5 text-right">3D</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.moved_parts.map((mp) => (
                      <tr key={mp.unit_id} className="border-t border-[var(--color-border)] hover:bg-[var(--color-surface-subtle)]">
                        <td className="px-2 py-1.5 font-medium text-[var(--color-brand)]">{mp.part_no}</td>
                        <td className="px-2 py-1.5">{mp.from_step !== null ? `Step ${mp.from_step}` : '—'}</td>
                        <td className="px-2 py-1.5">{mp.to_step !== null ? `Step ${mp.to_step}` : '—'}</td>
                        <td className="px-2 py-1.5 text-right">
                          <Button
                            variant="secondary"
                            size="sm"
                            leftIcon={<Crosshair size={11} aria-hidden="true" />}
                            onClick={() => {
                              onLocatePart(mp.unit_id);
                              onClose();
                            }}
                          >
                            Locate
                          </Button>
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
              <div className="font-semibold text-[var(--color-brand)]">
                Direction changes ({data.direction_diffs.length})
              </div>
              <div className="max-h-36 overflow-auto border border-[var(--color-border)] rounded-lg">
                <table className="w-full text-[11px]">
                  <thead className="bg-[var(--color-surface-subtle)] text-[var(--color-text-muted)]">
                    <tr>
                      <th className="px-2 py-1.5 text-left">Part</th>
                      <th className="px-2 py-1.5 text-left">Build A</th>
                      <th className="px-2 py-1.5 text-left">Build B</th>
                      <th className="px-2 py-1.5 text-right">3D</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.direction_diffs.map((dd) => (
                      <tr key={dd.unit_id} className="border-t border-[var(--color-border)] hover:bg-[var(--color-surface-subtle)]">
                        <td className="px-2 py-1.5 font-medium text-[var(--color-brand)]">{dd.part_no}</td>
                        <td className="px-2 py-1.5 font-mono">[{dd.dir_a.join(', ')}]</td>
                        <td className="px-2 py-1.5 font-mono">[{dd.dir_b.join(', ')}]</td>
                        <td className="px-2 py-1.5 text-right">
                          <Button
                            variant="secondary"
                            size="sm"
                            leftIcon={<Crosshair size={11} aria-hidden="true" />}
                            onClick={() => {
                              onLocatePart(dd.unit_id);
                              onClose();
                            }}
                          >
                            Locate
                          </Button>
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
    </ModalShell>
  );
};
