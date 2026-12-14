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
  onWatchPlayback,
}) => (
  <div className="rounded-lg bg-white border border-slate-200 p-1.5 space-y-1.5">
    <div className="flex items-center gap-1">
      <button
        type="button"
        data-testid="auto-record-btn"
        onClick={() =>
          onAutoRecord(sequencedCount > 0 && remainingLeafCount > 0 ? 'remaining' : 'full', autoGranularity)
        }
        disabled={isAutoRunning}
        className="flex-1 py-1.5 px-2 rounded-md bg-[#0B2A4A] hover:bg-[#133b66] text-white text-[11px] font-semibold flex items-center justify-center gap-1.5 disabled:opacity-50"
      >
        <Sparkles size={12} />
        {isAutoRunning
          ? 'Solving…'
          : sequencedCount > 0 && remainingLeafCount > 0
          ? 'Auto Remaining'
          : 'Auto-Record'}
      </button>
      {isAutoRunning && onStopUseBestAutoRecord ? (
        <button
          type="button"
          onClick={onStopUseBestAutoRecord}
          className="px-2 py-1.5 rounded-md border border-amber-400 bg-amber-50 hover:bg-amber-100 text-amber-900 text-[11px] font-semibold shrink-0"
          title="Stop candidate search early and apply best evaluated strategy so far"
        >
          Stop &amp; Best
        </button>
      ) : (
        recordedStepsCount > 0 && (
          <button
            type="button"
            onClick={onWatchPlayback}
            className="px-2 py-1.5 rounded-md border border-emerald-600/40 bg-emerald-50 text-emerald-800 hover:bg-emerald-100 text-[11px] font-semibold flex items-center gap-1 shrink-0"
            title="Watch animated assembly playback"
          >
            <Clapperboard size={12} />
            Play
          </button>
        )
      )}
      {onOpenBomRoles && (
        <button
          type="button"
          onClick={onOpenBomRoles}
          className="px-2 py-1.5 rounded-md border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-semibold text-slate-700 shrink-0"
          title="Edit part roles and BOM metadata"
        >
          Roles
        </button>
      )}
      <button
        type="button"
        onClick={onToggleAutoSetup}
        aria-expanded={showAutoSetup}
        aria-label="Solver options"
        title="Solver strategy & options"
        className={`p-1.5 rounded-md border transition-colors shrink-0 ${
          showAutoSetup
            ? 'border-[#3F7CCB] bg-blue-50 text-[#0B2A4A]'
            : 'border-slate-300 bg-white hover:bg-slate-100 text-slate-600'
        }`}
      >
        <SlidersHorizontal size={13} />
      </button>
    </div>
    <HardwareClusterCard clusters={fastenerSuggestions} onGroupFastener={onGroupFastener} />
    {showAutoSetup && (
      <div className="px-1.5 pb-1.5 space-y-1.5 border-t border-slate-100 pt-1.5">
        <div className="grid grid-cols-2 gap-1">
          {onChangeStrategy && (
            <select
              value={strategy}
              onChange={(e) => onChangeStrategy(e.target.value as SequenceStrategyChoice)}
              aria-label="Build strategy"
              className="px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-[#0B2A4A]"
            >
              {SEQUENCE_STRATEGIES.filter((s) => !s.isAdvanced).map((s) => (
                <option key={s.value} value={s.value}>{s.label}</option>
              ))}
              {advancedMode && (
                <optgroup label="Advanced">
                  {SEQUENCE_STRATEGIES.filter((s) => s.isAdvanced).map((s) => (
                    <option key={s.value} value={s.value}>{s.label}</option>
                  ))}
                </optgroup>
              )}
            </select>
          )}
          {onChangeCategoryProfile && (
            <select
              value={categoryProfile}
              onChange={(e) => onChangeCategoryProfile(e.target.value as CategoryProfileChoice)}
              disabled={strategy.startsWith('mounting_tree_')}
              title={
                strategy.startsWith('mounting_tree_')
                  ? 'Profile is not used by Mounting Tree strategies'
                  : 'Assembly domain profile'
              }
              aria-label="Model profile"
              className="px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-slate-700 disabled:opacity-50"
            >
              {CATEGORY_PROFILES.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </select>
          )}
        </div>
        {(strategy === 'line_sweep' || strategy === 'exposure_peel') && (
          <div className="flex items-center gap-1.5 pt-0.5">
            {strategy === 'line_sweep' && onChangeLineAxis && (
              <label className="flex items-center gap-1 text-[11px] text-slate-700 font-semibold">
                <span>Sweep:</span>
                <select
                  value={lineAxis ?? ''}
                  onChange={(e) => {
                    const v = e.target.value;
                    onChangeLineAxis(v ? (v as '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z') : null);
                  }}
                  aria-label="Line sweep axis"
                  className="px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-[#0B2A4A]"
                >
                  {LINE_AXIS_OPTIONS.map((o) => (
                    <option key={o.value ?? 'auto'} value={o.value ?? ''}>{o.label}</option>
                  ))}
                </select>
              </label>
            )}
            {strategy === 'exposure_peel' && onChangeExposureBandMargin && (
              <label className="flex items-center gap-1 text-[11px] text-slate-700 font-semibold">
                <span>Band:</span>
                <input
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
                  aria-label="Exposure band margin"
                  className="w-14 px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-[#0B2A4A]"
                />
              </label>
            )}
          </div>
        )}
        <div className="flex items-center justify-between gap-1">
          <select
            value={autoGranularity}
            onChange={(e) => onChangeAutoGranularity(e.target.value as AutoRecordGranularity)}
            aria-label="Auto-record granularity"
            className="flex-1 min-w-0 px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-slate-700"
          >
            {AUTO_GRANULARITY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
          {onChangeFastenerOrder && (
            <select
              value={fastenerOrder}
              onChange={(e) => onChangeFastenerOrder(e.target.value as 'after_host' | 'batch_end')}
              aria-label="Fastener order preference"
              className="px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-slate-700"
              title="Fastener scheduling preference"
            >
              {FASTENER_ORDER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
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
                  className={`px-1.5 py-0.5 rounded text-[11px] font-semibold border transition-colors ${
                    isWinner
                      ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                      : 'bg-slate-50 text-slate-700 border-slate-300 hover:bg-blue-50 disabled:opacity-60'
                  }`}
                  title={`${sc.label}: ${sc.warnings} root issue(s), ${sc.steps} steps${sc.termination_reason ? ` (${sc.termination_reason})` : ''}`}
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
