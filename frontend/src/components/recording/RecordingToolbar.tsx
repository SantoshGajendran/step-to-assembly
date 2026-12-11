import React from 'react';
import { ChevronDown, ChevronRight, Eye, EyeOff, Layers, Redo2, Trash2, Undo2 } from 'lucide-react';
import type { SequenceProvenance, SimulationBadge } from '../../types';

export type SelectionLevel = 'part' | 'subassembly' | 'identical';

export const RecordingToolbar: React.FC<{
  sequencedCount: number;
  activeTotalCount: number;
  suppressedCount: number;
  remainingLeafCount: number;
  pct: number;
  canUndo: boolean;
  canRedo: boolean;
  hasSteps: boolean;
  provenance?: SequenceProvenance | null;
  simBadge?: SimulationBadge | null;
  selectionLevel: SelectionLevel;
  matchIdenticalByGeometry: boolean;
  showGhosts: boolean;
  xrayMode: boolean;
  selectedSeqUnitId: string | null;
  showViewOptions: boolean;
  onToggleViewOptions: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onRequestClear: () => void;
  onChangeSelectionLevel: (lvl: SelectionLevel) => void;
  onToggleMatchGeometry: () => void;
  onToggleGhosts: () => void;
  onToggleXray: () => void;
  onHideSelected: () => void;
  onIsolateSelected: () => void;
  onUnhideAll: () => void;
}> = ({
  sequencedCount,
  activeTotalCount,
  suppressedCount,
  remainingLeafCount,
  pct,
  canUndo,
  canRedo,
  hasSteps,
  provenance,
  simBadge,
  selectionLevel,
  matchIdenticalByGeometry,
  showGhosts,
  xrayMode,
  selectedSeqUnitId,
  showViewOptions,
  onToggleViewOptions,
  onUndo,
  onRedo,
  onRequestClear,
  onChangeSelectionLevel,
  onToggleMatchGeometry,
  onToggleGhosts,
  onToggleXray,
  onHideSelected,
  onIsolateSelected,
  onUnhideAll,
}) => (
  <>
    <div className="flex items-center justify-between">
      <span className="font-bold text-[#0B2A4A]">
        {sequencedCount} of {activeTotalCount} parts sequenced
        {suppressedCount > 0 && (
          <span className="ml-1 text-[11px] font-normal text-amber-700">
            ({suppressedCount} suppressed)
          </span>
        )}
      </span>
      <div className="flex items-center gap-1">
        <button
          onClick={onUndo}
          disabled={!canUndo}
          aria-label="Undo"
          className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
          title="Undo"
        >
          <Undo2 size={13} />
        </button>
        <button
          onClick={onRedo}
          disabled={!canRedo}
          aria-label="Redo"
          className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
          title="Redo"
        >
          <Redo2 size={13} />
        </button>
        <button
          onClick={onRequestClear}
          disabled={!hasSteps}
          aria-label="Clear sequence"
          className="p-1 rounded border border-slate-300 bg-white hover:bg-red-50 text-red-600 disabled:opacity-35"
          title="Clear sequence"
        >
          <Trash2 size={13} />
        </button>
      </div>
    </div>

    <div className="w-full h-1.5 bg-slate-200 rounded overflow-hidden">
      <div className="h-full bg-[#3F7CCB] transition-all" style={{ width: `${pct}%` }} />
    </div>
    {remainingLeafCount === 0 && activeTotalCount > 0 && (
      <div className="text-[11px] text-emerald-700 font-semibold">
        All {activeTotalCount} parts sequenced!
      </div>
    )}
    {(provenance || simBadge) && (
      <div data-testid="provenance-status-strip" className="flex flex-wrap gap-1 text-[11px] font-semibold">
        {provenance && (
          <>
            <span className="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-300 text-slate-700">
              State: {provenance.generation_state}
            </span>
            <span className="px-1.5 py-0.5 rounded bg-blue-50 border border-blue-200 text-[#0B2A4A]">
              Strategy: {provenance.strategy_conformance}
            </span>
            <span
              className={`px-1.5 py-0.5 rounded border ${
                provenance.physical_status === 'clean'
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                  : 'bg-amber-50 border-amber-200 text-amber-800'
              }`}
            >
              Physical: {provenance.physical_status}
            </span>
          </>
        )}
        {simBadge && (
          <span
            className={`px-1.5 py-0.5 rounded border ${
              simBadge.status === 'passed' || simBadge.status === 'passed_with_unchecked'
                ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                : simBadge.status === 'stale'
                  ? 'bg-amber-50 border-amber-200 text-amber-800'
                  : 'bg-slate-50 border-slate-300 text-slate-700'
            }`}
          >
            Sim: {simBadge.label}
          </span>
        )}
      </div>
    )}

    <div className="space-y-1">
      <div className="grid grid-cols-3 gap-1">
        {([
          ['part', 'Part'],
          ['subassembly', 'Sub-assembly'],
          ['identical', 'All identical'],
        ] as const).map(([lvl, lbl]) => (
          <button
            key={lvl}
            onClick={() => onChangeSelectionLevel(lvl)}
            className={`py-1 rounded border text-[11px] font-semibold ${
              selectionLevel === lvl
                ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
            }`}
          >
            {lbl}
          </button>
        ))}
      </div>
      {selectionLevel === 'identical' && (
        <label className="flex items-center gap-1.5 text-[11px] text-slate-600">
          <input
            type="checkbox"
            checked={matchIdenticalByGeometry}
            onChange={onToggleMatchGeometry}
          />
          Match identical geometry (mesh) instead of Part No.
        </label>
      )}
    </div>

    <div className="rounded border border-slate-200 bg-white">
      <button
        type="button"
        onClick={onToggleViewOptions}
        className="w-full px-2 py-1.5 flex items-center justify-between text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
        aria-expanded={showViewOptions}
      >
        <span>View options</span>
        {showViewOptions ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
      </button>
      {showViewOptions && (
        <div className="px-1.5 pb-1.5 pt-1 border-t border-slate-100 flex items-center gap-1 flex-wrap">
          <button
            onClick={onToggleGhosts}
            className={`px-2 py-1 rounded border text-[11px] font-semibold flex items-center gap-1 ${
              showGhosts ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-500'
            }`}
          >
            {showGhosts ? <Eye size={11} /> : <EyeOff size={11} />}
            Ghosts
          </button>
          <button
            onClick={onToggleXray}
            className={`px-2 py-1 rounded border text-[11px] font-semibold flex items-center gap-1 ${
              xrayMode ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            <Layers size={11} />
            X-Ray
          </button>
          <button
            onClick={onHideSelected}
            disabled={!selectedSeqUnitId}
            className="px-1.5 py-1 rounded border border-slate-300 bg-white text-[11px] font-semibold disabled:opacity-40"
          >
            Hide
          </button>
          <button
            onClick={onIsolateSelected}
            disabled={!selectedSeqUnitId}
            className="px-1.5 py-1 rounded border border-slate-300 bg-white text-[11px] font-semibold disabled:opacity-40"
          >
            Isolate
          </button>
          <button
            onClick={onUnhideAll}
            className="px-1.5 py-1 rounded border border-slate-300 bg-white text-[11px] font-semibold"
          >
            Show All
          </button>
        </div>
      )}
    </div>
  </>
);
