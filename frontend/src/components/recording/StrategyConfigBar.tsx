import React from 'react';
import { ChevronDown, ChevronRight, Clapperboard, Sparkles } from 'lucide-react';
import type {
  CategoryProfileChoice,
  SequenceStrategyChoice,
  StrategyScore,
} from '../../types';
import { HardwareClusterCard } from './HardwareClusterCard';

export type AutoRecordGranularity = 'units' | 'leaves';

export const StrategyConfigBar: React.FC<{
  advancedMode: boolean;
  showAutoSetup: boolean;
  onToggleAutoSetup: () => void;
  sequencedCount: number;
  remainingLeafCount: number;
  isAutoRunning: boolean;
  recordedStepsCount: number;
  validating: boolean;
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
  onValidateSequence?: () => void;
}> = ({
  advancedMode,
  showAutoSetup,
  onToggleAutoSetup,
  sequencedCount,
  remainingLeafCount,
  isAutoRunning,
  recordedStepsCount,
  validating,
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
  onValidateSequence,
}) => (
  <div className="rounded bg-white border border-slate-200">
    <button
      type="button"
      onClick={onToggleAutoSetup}
      className="w-full px-2 py-1.5 flex items-center justify-between text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
      aria-expanded={showAutoSetup}
    >
      <span>{advancedMode ? 'Auto-record setup' : 'Advanced Solver Options'}</span>
      {showAutoSetup ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
    </button>
    <div className="px-1.5 pb-1.5 flex items-center gap-1">
      <button
        type="button"
        data-testid="auto-record-btn"
        onClick={() =>
          onAutoRecord(sequencedCount > 0 && remainingLeafCount > 0 ? 'remaining' : 'full', autoGranularity)
        }
        disabled={isAutoRunning}
        className="flex-1 py-1.5 rounded bg-[#0B2A4A] hover:bg-[#133b66] text-white text-[11px] font-semibold flex items-center justify-center gap-1 disabled:opacity-50"
      >
        <Sparkles size={12} />
        {sequencedCount > 0 && remainingLeafCount > 0 ? 'Auto Remaining' : 'Auto-Record'}
      </button>
      {onOpenBomRoles && (
        <button
          type="button"
          onClick={onOpenBomRoles}
          className="px-2 py-1.5 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-semibold text-slate-700"
        >
          Roles / BOM
        </button>
      )}
    </div>
    {(showAutoSetup || advancedMode) && (
      <div className="px-1.5 pb-1.5 space-y-1.5 border-t border-slate-100 pt-1.5">
        <div className="grid grid-cols-2 gap-1">
          {onChangeStrategy && (
            <select
              value={strategy}
              onChange={(e) => onChangeStrategy(e.target.value as SequenceStrategyChoice)}
              aria-label="Build strategy"
              className="px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-[#0B2A4A]"
            >
              <option value="auto">Strategy: Auto (Best)</option>
              <option value="outside_in">Strategy: Reverse Disassembly</option>
              <option value="bottom_up">Strategy: Bottom-Up</option>
              <option value="exposure_peel">Strategy: Exposure Peel</option>
              <option value="line_sweep">Strategy: Line Sweep</option>
              {advancedMode && (
                <optgroup label="Advanced">
                  <option value="inside_out">Strategy: Inside-Out</option>
                  <option value="subassembly_first">Strategy: Sub-assembly</option>
                  <option value="axial_stack">Strategy: Axial Stack</option>
                  <option value="beam">Strategy: Beam Search</option>
                  <option value="mounting_tree_dfs">Strategy: Mounting Tree (DFS)</option>
                  <option value="mounting_tree_bfs">Strategy: Mounting Tree (BFS)</option>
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
              <option value="generic">Profile: Generic CAD</option>
              <option value="enclosure">Profile: Cabinet / Enclosure</option>
              <option value="mechanical_frame">Profile: Mechanical Frame</option>
              <option value="electrical_panel">Profile: Electrical Panel</option>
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
                  <option value="">Auto</option>
                  <option value="+X">+X</option>
                  <option value="-X">-X</option>
                  <option value="+Y">+Y</option>
                  <option value="-Y">-Y</option>
                  <option value="+Z">+Z</option>
                  <option value="-Z">-Z</option>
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
            <option value="units">Sub-asms + loose parts</option>
            <option value="leaves">Individual parts</option>
          </select>
          {onChangeFastenerOrder && (
            <select
              value={fastenerOrder}
              onChange={(e) => onChangeFastenerOrder(e.target.value as 'after_host' | 'batch_end')}
              aria-label="Fastener order preference"
              className="px-1 py-0.5 rounded border border-slate-300 bg-slate-50 text-[11px] font-semibold text-slate-700"
              title="Fastener scheduling preference"
            >
              <option value="after_host">Fasteners: After Host</option>
              <option value="batch_end">Fasteners: Batch End</option>
            </select>
          )}
          {isAutoRunning && onStopUseBestAutoRecord && (
            <button
              type="button"
              onClick={onStopUseBestAutoRecord}
              className="px-1.5 py-1 rounded border border-amber-400 bg-amber-50 hover:bg-amber-100 text-amber-900 text-[11px] font-semibold shrink-0"
              title="Stop candidate search early and apply best evaluated strategy so far"
            >
              Stop &amp; Use Best
            </button>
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
        <HardwareClusterCard clusters={fastenerSuggestions} onGroupFastener={onGroupFastener} />
        {recordedStepsCount > 0 && (
          <div className="flex items-center gap-1">
            <button
              onClick={onWatchPlayback}
              className="flex-1 py-1 rounded border border-emerald-600 bg-emerald-50 text-emerald-800 hover:bg-emerald-100 text-[11px] font-semibold flex items-center justify-center gap-1"
            >
              <Clapperboard size={12} />
              Watch playback
            </button>
            {onValidateSequence && (
              <button
                onClick={onValidateSequence}
                disabled={validating}
                className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] text-[11px] font-semibold disabled:opacity-45"
                title="Validate support & clearance without changing order"
              >
                Validate
              </button>
            )}
          </div>
        )}
      </div>
    )}
  </div>
);
