import React, { useMemo, useState } from 'react';
import { Camera, Layers, RotateCcw, Search } from 'lucide-react';
import type { StepCamera, SubassemblySpec } from '../types';
import { pluralize } from '../utils/format';
import { Badge, Button, Input } from './ui';

export const SubassemblyPanel: React.FC<{
  subassemblies: SubassemblySpec[];
  singlePartSubassemblies: string[];
  activeSubassembly: SubassemblySpec | null;
  explodeFactor: number;
  subassemblyCameras?: Record<string, StepCamera>;
  hardwareClusters?: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onSelectSubassembly: (sub: SubassemblySpec | null) => void;
  onExplodeChange: (val: number) => void;
  onSetSubCamera?: (subKey: string) => void;
  onClearSubCamera?: (subKey: string) => void;
  onFlattenSub?: (subKey: string) => void;
  onGroupCluster?: (partNo: string, leafIds: string[]) => void;
}> = ({
  subassemblies,
  singlePartSubassemblies,
  activeSubassembly,
  explodeFactor,
  subassemblyCameras = {},
  hardwareClusters = [],
  onSelectSubassembly,
  onExplodeChange,
  onSetSubCamera,
  onClearSubCamera,
  onFlattenSub,
  onGroupCluster,
}) => {
  const [filterQuery, setFilterQuery] = useState('');

  const filteredSubs = useMemo(() => {
    const q = filterQuery.trim().toLowerCase();
    if (!q) return subassemblies;
    return subassemblies.filter(
      (s) =>
        s.part_no.toLowerCase().includes(q) ||
        s.step_name.toLowerCase().includes(q) ||
        s.base_part_no.toLowerCase().includes(q)
    );
  }, [filterQuery, subassemblies]);

  const explodePct = Math.round(explodeFactor * 100);

  return (
    <div className="flex flex-col h-full overflow-auto space-y-2.5">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <Button
          variant={!activeSubassembly ? 'primary' : 'secondary'}
          size="sm"
          onClick={() => onSelectSubassembly(null)}
        >
          Full assembly
        </Button>
        {activeSubassembly && (
          <div className="flex items-center gap-1.5 text-[11px]">
            <span className="text-[var(--color-text-muted)] font-medium">Explode</span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={explodeFactor}
              aria-label="Explode amount"
              onChange={(e) => onExplodeChange(parseFloat(e.target.value))}
              className="w-20 accent-[var(--color-accent)] cursor-pointer"
            />
            <span className="w-8 text-right tabular-nums text-[var(--color-text-subtle)] font-medium">
              {explodePct}%
            </span>
            {explodeFactor > 0 && (
              <button
                type="button"
                onClick={() => onExplodeChange(0)}
                aria-label="Reset explode"
                title="Reset explode"
                className="p-1 rounded hover:bg-[var(--color-surface-muted)] text-[var(--color-text-subtle)] hover:text-[var(--color-brand)] cursor-pointer"
              >
                <RotateCcw size={12} aria-hidden="true" />
              </button>
            )}
          </div>
        )}
      </div>

      {subassemblies.length > 5 && (
        <Input
          value={filterQuery}
          onChange={(e) => setFilterQuery(e.target.value)}
          onClear={() => setFilterQuery('')}
          clearLabel="Clear search"
          aria-label="Search subassemblies"
          placeholder="Search subassemblies..."
          leftIcon={<Search size={12} />}
          containerClassName="w-full"
        />
      )}

      {filteredSubs.length === 0 ? (
        <div className="p-3 rounded-lg border border-dashed border-[var(--color-border-strong)] text-center text-[11px] text-[var(--color-text-subtle)]">
          No matching subassemblies.
        </div>
      ) : (
        filteredSubs.map((sub, idx) => {
          const subKey = sub.subassembly_id || sub.representative_id || `${sub.part_no}-${idx}`;
          const activeKey = activeSubassembly
            ? activeSubassembly.subassembly_id || activeSubassembly.representative_id || activeSubassembly.part_no
            : null;
          const isActive = activeKey === subKey;
          const hasCam = !!subassemblyCameras[subKey];
          return (
            <div
              key={subKey}
              role="button"
              tabIndex={0}
              aria-pressed={isActive}
              onClick={() => onSelectSubassembly(sub)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onSelectSubassembly(sub);
                }
              }}
              className={`p-2.5 rounded-lg border cursor-pointer transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent)] ${
                isActive
                  ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)] shadow-sm'
                  : 'border-[var(--color-border)] bg-[var(--color-surface)] hover:border-[var(--color-accent-border)]'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-bold text-[var(--color-brand)] truncate" title={sub.part_no}>
                  {sub.part_no}
                </span>
                <Badge tone="info">Qty {sub.qty_per_top_level}</Badge>
              </div>
              <div className="mt-1.5 text-[11px] text-[var(--color-text-muted)] flex items-center justify-between gap-2">
                <span className="truncate" title={sub.base_part_no}>
                  Base: <strong className="text-[var(--color-brand)]">{sub.base_part_no}</strong>
                </span>
                <span className="text-[var(--color-text-subtle)] shrink-0">
                  {pluralize(sub.part_count, 'part')}
                </span>
              </div>
              {(onSetSubCamera || onFlattenSub) && (
                <div
                  className="mt-2 pt-2 border-t border-[var(--color-border)] flex items-center gap-1.5"
                  onClick={(e) => e.stopPropagation()}
                >
                  {onSetSubCamera && (
                    <Button
                      variant="secondary"
                      size="sm"
                      leftIcon={<Camera size={11} aria-hidden="true" />}
                      onClick={() =>
                        hasCam && onClearSubCamera ? onClearSubCamera(subKey) : onSetSubCamera(subKey)
                      }
                      className={
                        hasCam
                          ? 'bg-[var(--color-success-soft)] border-[var(--color-success-border)] text-[var(--color-success-text)]'
                          : ''
                      }
                    >
                      {hasCam ? 'Saved view' : 'Save view'}
                    </Button>
                  )}
                  {onFlattenSub && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => onFlattenSub(subKey)}
                      title="Ungroup this subassembly into separate parts"
                    >
                      Ungroup
                    </Button>
                  )}
                </div>
              )}
            </div>
          );
        })
      )}

      {hardwareClusters.length > 0 && onGroupCluster && (
        <div className="p-2.5 rounded-lg bg-[var(--color-surface-subtle)] border border-[var(--color-border)] space-y-1.5 text-[11px]">
          <div className="font-bold text-[var(--color-brand)] flex items-center gap-1.5">
            <Layers size={12} aria-hidden="true" />
            Repeated hardware ({hardwareClusters.length})
          </div>
          {hardwareClusters.slice(0, 6).map((cl) => (
            <div key={`${cl.part_no}-${cl.mesh_id}`} className="flex items-center justify-between gap-2">
              <span className="truncate text-[var(--color-text-muted)]">
                {cl.part_no} ×{cl.count}
              </span>
              <Button
                variant="primary"
                size="sm"
                onClick={() => onGroupCluster(cl.part_no, cl.leaf_ids)}
              >
                Group
              </Button>
            </div>
          ))}
          {hardwareClusters.length > 6 && (
            <div className="text-[10px] text-[var(--color-text-subtle)]">
              +{hardwareClusters.length - 6} more groups
            </div>
          )}
        </div>
      )}

      {singlePartSubassemblies.length > 0 && (
        <div className="p-2.5 rounded-lg bg-[var(--color-warning-soft)] border border-[var(--color-warning-border)] text-[11px] text-[var(--color-warning-text)]">
          <div className="font-bold mb-0.5 text-[var(--color-brand)]">Single-part groups</div>
          <div>{singlePartSubassemblies.join(', ')}</div>
        </div>
      )}
    </div>
  );
};
