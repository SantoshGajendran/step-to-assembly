import React from 'react';
import { Sparkles } from 'lucide-react';
import type { MountingTree } from '../../types';
import { Button } from '../ui';

export const MountingTreeTab: React.FC<{
  mountingTree: MountingTree | null;
  onGenerate?: () => void;
  isGenerating?: boolean;
}> = ({ mountingTree, onGenerate, isGenerating = false }) => (
  <div className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] p-3 space-y-2.5">
    {!mountingTree ? (
      <div className="py-6 text-center space-y-2.5">
        <div className="text-xs font-semibold text-[var(--color-brand)]">No mounting tree yet</div>
        <p className="text-[11px] text-[var(--color-text-subtle)]">
          Generate steps to see how parts attach to each other.
        </p>
        {onGenerate && (
          <Button
            variant="primary"
            size="sm"
            loading={isGenerating}
            leftIcon={<Sparkles size={13} aria-hidden="true" />}
            onClick={onGenerate}
          >
            Generate steps
          </Button>
        )}
      </div>
    ) : (
      <>
        <div className="text-[11px] text-[var(--color-text-muted)]">
          Base part: <span className="font-semibold text-[var(--color-brand)]">{mountingTree.root_unit_id}</span>
        </div>
        {mountingTree.warnings.map((warning) => (
          <div
            key={warning}
            className="rounded-md border border-[var(--color-warning-border)] bg-[var(--color-warning-soft)] px-2.5 py-1.5 text-[11px] text-[var(--color-warning-text)]"
          >
            {warning}
          </div>
        ))}
        <div className="space-y-1">
          {mountingTree.nodes.map((node) => (
            <div
              key={node.unit_id}
              className="flex items-center justify-between gap-2 rounded-md border border-[var(--color-border)] px-2 py-1.5 text-[11px]"
            >
              <span className="font-semibold text-[var(--color-brand)] truncate">{node.unit_id}</span>
              <span
                className={
                  node.unsupported
                    ? 'text-[var(--color-warning-text)] shrink-0'
                    : 'text-[var(--color-text-subtle)] shrink-0'
                }
              >
                {node.parent_unit_id ? `On ${node.parent_unit_id}` : 'Base'} · {Math.round(node.confidence * 100)}%
              </span>
            </div>
          ))}
        </div>
        {mountingTree.cross_edges.length > 0 && (
          <div className="pt-2 border-t border-[var(--color-border)] space-y-1">
            <div className="text-[11px] font-semibold text-[var(--color-brand)]">Extra connections</div>
            {mountingTree.cross_edges.map((edge) => (
              <div
                key={`${edge.before_unit_id}-${edge.after_unit_id}-${edge.reason}`}
                className="text-[11px] text-[var(--color-text-muted)]"
              >
                {edge.before_unit_id} → {edge.after_unit_id} ·{' '}
                {edge.confirmed ? 'confirmed' : 'suggested'}
              </div>
            ))}
          </div>
        )}
      </>
    )}
  </div>
);
