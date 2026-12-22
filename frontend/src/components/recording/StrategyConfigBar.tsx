import React from 'react';
import { Clapperboard, SlidersHorizontal, Sparkles } from 'lucide-react';
import type {
  CategoryProfileChoice,
  SequenceStrategyChoice,
  StrategyScore,
} from '../../types';
import { HardwareClusterCard } from './HardwareClusterCard';
import {
  SEQUENCE_STRATEGIES,
  CATEGORY_PROFILES,
  FASTENER_ORDER_OPTIONS,
  LINE_AXIS_OPTIONS,
  AUTO_GRANULARITY_OPTIONS,
} from '../../constants/strategies';
import { Button, Input, Select } from '../ui';

export type AutoRecordGranularity = 'units' | 'leaves';

export const StrategyConfigBar: React.FC<{
  advancedMode: boolean;
  showAutoSetup: boolean;
  onToggleAutoSetup: () => void;
  sequencedCount: number;
  remainingLeafCount: number;
  isAutoRunning: boolean;
  recordedStepsCount: number;
  autoGranularity: AutoRecordGranularity;
  onChangeAutoGranularity: (g: AutoRecordGranularity) => void;
  strategy: SequenceStrategyChoice;
  categoryProfile: CategoryProfileChoice;
  fastenerOrder: 'after_host' | 'batch_end';
  selectedStrategy: Exclude<SequenceStrategyChoice, 'auto'> | null;
  strategyScores: StrategyScore[];
  lineAxis: '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z' | null;
  exposureBandMargin: number;
  fastenerSuggestions: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onOpenBomRoles?: () => void;
  onChangeStrategy?: (s: SequenceStrategyChoice) => void;
  onChangeCategoryProfile?: (p: CategoryProfileChoice) => void;
  onChangeFastenerOrder?: (f: 'after_host' | 'batch_end') => void;
  onChangeLineAxis?: (ax: '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z' | null) => void;
  onChangeExposureBandMargin?: (m: number) => void;
  onAutoRecord: (mode: 'full' | 'remaining', granularity: AutoRecordGranularity, strategyOverride?: SequenceStrategyChoice) => void;
  onStopUseBestAutoRecord?: () => void;
  onGroupFastener: (partNo: string) => void;
  onPreviewCluster?: (leafIds: string[]) => void;
  onWatchPlayback: () => void;
}> = ({
  advancedMode,
  showAutoSetup,
  onToggleAutoSetup,
  sequencedCount,
  remainingLeafCount,
  isAutoRunning,
  recordedStepsCount,
  autoGranularity,
  onChangeAutoGranularity,
  strategy,
  categoryProfile,
  fastenerOrder,
  selectedStrategy,
  strategyScores,
  lineAxis,
  exposureBandMargin,
  fastenerSuggestions,
  onOpenBomRoles,
  onChangeStrategy,
  onChangeCategoryProfile,
  onChangeFastenerOrder,
  onChangeLineAxis,
  onChangeExposureBandMargin,
  onAutoRecord,
  onStopUseBestAutoRecord,
  onGroupFastener,
  onPreviewCluster,
  onWatchPlayback,
}) => (
  <div className="rounded-lg bg-[var(--color-surface)] border border-[var(--color-border)] p-2 space-y-2">
    <div className="flex items-center gap-1.5">
      <Button
        variant="primary"
        size="sm"
        data-testid="auto-record-btn"
        loading={isAutoRunning}
        leftIcon={!isAutoRunning ? <Sparkles size={12} aria-hidden="true" /> : undefined}
        onClick={() =>
          onAutoRecord(sequencedCount > 0 && remainingLeafCount > 0 ? 'remaining' : 'full', autoGranularity)
        }
        className="flex-1"
      >
        {isAutoRunning
          ? 'Solving...'
          : sequencedCount > 0 && remainingLeafCount > 0
          ? 'Fill remaining'
          : 'Generate steps'}
      </Button>
      {isAutoRunning && onStopUseBestAutoRecord ? (
        <Button
          variant="secondary"
          size="sm"
          onClick={onStopUseBestAutoRecord}
          className="border-[var(--color-warning-border)] bg-[var(--color-warning-soft)] text-[var(--color-warning-text)]"
          title="Stop early and use the best result so far"
        >
          Stop &amp; keep best
        </Button>
      ) : (
        recordedStepsCount > 0 && (
          <Button
            variant="secondary"
            size="sm"
            leftIcon={<Clapperboard size={12} aria-hidden="true" />}
            onClick={onWatchPlayback}
            className="border-[var(--color-success-border)] bg-[var(--color-success-soft)] text-[var(--color-success-text)]"
            title="Watch assembly animation"
          >
            Play
          </Button>
        )
      )}
      {onOpenBomRoles && (
        <Button
          variant="secondary"
          size="sm"
          onClick={onOpenBomRoles}
          title="Edit parts and roles"
        >
          Roles
        </Button>
      )}
      <button
        type="button"
        onClick={onToggleAutoSetup}
        aria-expanded={showAutoSetup}
        aria-label="Step generation options"
        title="Step generation options"
        className={`ui-btn ui-btn-sm px-2 ${
          showAutoSetup
            ? 'bg-[var(--color-accent-soft)] border-[var(--color-accent)] text-[var(--color-brand)]'
            : 'ui-btn-secondary'
        }`}
      >
        <SlidersHorizontal size={13} aria-hidden="true" />
      </button>
    </div>

    <HardwareClusterCard
      clusters={fastenerSuggestions}
      onGroupFastener={onGroupFastener}
      onPreviewCluster={onPreviewCluster}
    />

    {showAutoSetup && (
      <div className="pt-2 border-t border-[var(--color-border)] space-y-2">
        <div className="grid grid-cols-2 gap-2">
          {onChangeStrategy && (
            <label className="flex flex-col gap-1 min-w-0">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--color-text-subtle)]">
                Order
              </span>
              <Select
                selectSize="sm"
                value={strategy}
                onChange={(e) => onChangeStrategy(e.target.value as SequenceStrategyChoice)}
                aria-label="Build order"
                className="w-full"
              >
                {SEQUENCE_STRATEGIES.map((s) => (
                  <option key={s.value} value={s.value}>{s.label}</option>
                ))}
              </Select>
            </label>
          )}
          {onChangeCategoryProfile && (
            <label className="flex flex-col gap-1 min-w-0">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--color-text-subtle)]">
                Product type
              </span>
              <Select
                selectSize="sm"
                value={categoryProfile}
                onChange={(e) => onChangeCategoryProfile(e.target.value as CategoryProfileChoice)}
                disabled={strategy.startsWith('mounting_tree_')}
                title={
                  strategy.startsWith('mounting_tree_')
                    ? 'Not used with Mounting Tree orders'
                    : 'Product type'
                }
                aria-label="Product type"
                className="w-full"
              >
                {CATEGORY_PROFILES.map((p) => (
                  <option key={p.value} value={p.value}>{p.label}</option>
                ))}
              </Select>
            </label>
          )}
        </div>

        {(strategy === 'line_sweep' || strategy === 'exposure_peel') && (
          <div className="flex items-center gap-2">
            {strategy === 'line_sweep' && onChangeLineAxis && (
              <label className="flex items-center gap-1.5 text-[11px] text-[var(--color-text-muted)] font-medium">
                <span>Direction</span>
                <Select
                  selectSize="sm"
                  value={lineAxis ?? ''}
                  onChange={(e) => {
                    const v = e.target.value;
                    onChangeLineAxis(v ? (v as '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z') : null);
                  }}
                  aria-label="Sweep direction"
                >
                  {LINE_AXIS_OPTIONS.map((o) => (
                    <option key={o.value ?? 'auto'} value={o.value ?? ''}>{o.label}</option>
                  ))}
                </Select>
              </label>
            )}
            {strategy === 'exposure_peel' && onChangeExposureBandMargin && (
              <label className="flex items-center gap-1.5 text-[11px] text-[var(--color-text-muted)] font-medium">
                <span>Layer margin</span>
                <Input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={exposureBandMargin ?? 0.25}
                  onChange={(e) => {
                    const num = Number(e.target.value);
                    if (!Number.isNaN(num)) {
                      onChangeExposureBandMargin(Math.max(0, Math.min(1, num)));
                    }
                  }}
                  aria-label="Layer margin"
                  containerClassName="w-16"
                />
              </label>
            )}
          </div>
        )}

        <div className="grid grid-cols-2 gap-2">
          <label className="flex flex-col gap-1 min-w-0">
            <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--color-text-subtle)]">
              Grouping
            </span>
            <Select
              selectSize="sm"
              value={autoGranularity}
              onChange={(e) => onChangeAutoGranularity(e.target.value as AutoRecordGranularity)}
              aria-label="Part grouping"
              className="w-full"
            >
              {AUTO_GRANULARITY_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </Select>
          </label>
          {onChangeFastenerOrder && (
            <label className="flex flex-col gap-1 min-w-0">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--color-text-subtle)]">
                Fasteners
              </span>
              <Select
                selectSize="sm"
                value={fastenerOrder}
                onChange={(e) => onChangeFastenerOrder(e.target.value as 'after_host' | 'batch_end')}
                aria-label="Fastener order"
                className="w-full"
              >
                {FASTENER_ORDER_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </Select>
            </label>
          )}
        </div>

        {advancedMode && strategyScores.length > 0 && (
          <div className="flex flex-wrap gap-1 pt-0.5">
            {strategyScores.map((sc) => {
              const isWinner = selectedStrategy === sc.id;
              const statusBadge =
                sc.status && sc.status !== 'completed'
                  ? sc.status === 'timed_out'
                    ? 'timeout'
                    : sc.status
                  : sc.warnings === 0
                  ? '0 ✓'
                  : `${sc.warnings}w`;
              return (
                <button
                  key={sc.id}
                  type="button"
                  disabled={isAutoRunning || sc.status === 'failed' || sc.status === 'skipped'}
                  onClick={() => {
                    onChangeStrategy?.(sc.id);
                    onAutoRecord('full', autoGranularity, sc.id);
                  }}
                  className={`px-2 py-0.5 rounded text-[11px] font-semibold border cursor-pointer transition-colors ${
                    isWinner
                      ? 'bg-[var(--color-brand)] text-white border-[var(--color-brand)]'
                      : 'bg-[var(--color-surface-subtle)] text-[var(--color-text-muted)] border-[var(--color-border-strong)] hover:bg-[var(--color-accent-soft)] disabled:opacity-50'
                  }`}
                  title={`${sc.label}: ${sc.warnings} issue(s), ${sc.steps} steps${sc.termination_reason ? ` (${sc.termination_reason})` : ''}`}
                >
                  {sc.label}: {statusBadge}
                </button>
              );
            })}
          </div>
        )}
      </div>
    )}
  </div>
);
