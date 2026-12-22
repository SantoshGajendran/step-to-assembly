import React from 'react';
import { Eye, EyeOff, Layers } from 'lucide-react';
import { HUDSlot } from './CanvasHUD';
import { Button } from './ui';
import type { AssemblyStep, SelectionLevel, SubassemblySpec } from '../types';

interface Pick3dControlsState {
  activeStepNumber: number | null;
  selectionLevel: SelectionLevel;
  matchIdenticalByGeometry: boolean;
  showGhosts: boolean;
  xrayMode: boolean;
  hasSelection: boolean;
  pickExplodeFactor: number;
  onChangePickExplode: (val: number) => void;
  onChangeSelectionLevel: (lvl: SelectionLevel) => void;
  onToggleMatchGeometry: () => void;
  onToggleGhosts: () => void;
  onToggleXray: () => void;
  onHideSelected: () => void;
  onIsolateSelected: () => void;
  onUnhideAll: () => void;
  onStopPick: () => void;
}

interface HudTopLeftProps {
  recordMode: boolean;
  buildPlaybackMode: boolean;
  activeSub: SubassemblySpec | null;
  buildOverlays: {
    arrows: boolean;
    labels: boolean;
    titleNote: boolean;
    counter: boolean;
    autoFrame: boolean;
  };
  playbackCounterInfo: {
    stepNum: number;
    totalSteps: number;
    partNum: number;
    totalParts: number;
    step: AssemblyStep | null;
  } | null;
  unsequencedWarningCount: number;
  hiddenLeafIds: Set<string>;
  isolatedLeafIds: Set<string> | null;
  onShowAll: () => void;
  pick3dControls?: Pick3dControlsState;
}

export function HudTopLeft({
  recordMode,
  buildPlaybackMode,
  activeSub,
  buildOverlays,
  playbackCounterInfo,
  unsequencedWarningCount,
  hiddenLeafIds,
  isolatedLeafIds,
  onShowAll,
  pick3dControls,
}: HudTopLeftProps) {
  return (
    <>
      {recordMode && !buildPlaybackMode && pick3dControls && (
        <HUDSlot elevated={false}>
          <div className="bg-white/95 backdrop-blur border border-orange-300 rounded-xl px-2.5 py-2 shadow-md text-[11px] space-y-1.5 max-w-sm">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-[#0B2A4A] flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-orange-500 shrink-0" />
                Picking for Step {pick3dControls.activeStepNumber ?? 1}
              </span>
              <button
                type="button"
                onClick={pick3dControls.onStopPick}
                className="px-1.5 py-0.5 rounded bg-orange-100 hover:bg-orange-200 text-orange-950 font-semibold text-[10px]"
              >
                Done picking
              </button>
            </div>
            <div className="flex items-center gap-1 flex-wrap">
              {([
                ['part', 'Part'],
                ['subassembly', 'Sub-assembly'],
                ['identical', 'All identical'],
              ] as const).map(([lvl, lbl]) => (
                <button
                  key={lvl}
                  type="button"
                  onClick={() => pick3dControls.onChangeSelectionLevel(lvl)}
                  className={`px-2 py-0.5 rounded border text-[10px] font-semibold ${
                    pick3dControls.selectionLevel === lvl
                      ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                      : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
                  }`}
                >
                  {lbl}
                </button>
              ))}
              <button
                type="button"
                onClick={pick3dControls.onToggleGhosts}
                className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
                  pick3dControls.showGhosts
                    ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]'
                    : 'bg-white border-slate-300 text-slate-500'
                }`}
                title="Toggle unsequenced ghost parts"
              >
                {pick3dControls.showGhosts ? <Eye size={10} /> : <EyeOff size={10} />}
                Ghosts
              </button>
              <button
                type="button"
                onClick={pick3dControls.onToggleXray}
                className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
                  pick3dControls.xrayMode
                    ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]'
                    : 'bg-white border-slate-300 text-slate-600'
                }`}
                title="Toggle X-Ray for sequenced parts"
              >
                <Layers size={10} />
                X-Ray
              </button>
              <button
                type="button"
                onClick={pick3dControls.onHideSelected}
                disabled={!pick3dControls.hasSelection}
                className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold disabled:opacity-40"
              >
                Hide
              </button>
              <button
                type="button"
                onClick={pick3dControls.onIsolateSelected}
                disabled={!pick3dControls.hasSelection}
                className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold disabled:opacity-40"
              >
                Isolate
              </button>
              <button
                type="button"
                onClick={pick3dControls.onUnhideAll}
                className="px-1.5 py-0.5 rounded border border-[var(--color-border-strong)] bg-[var(--color-surface)] text-[10px] font-semibold cursor-pointer"
              >
                Show all (U)
              </button>
            </div>
            <div className="flex items-center gap-2 pt-0.5 border-t border-orange-100">
              <span className="text-[10px] font-semibold text-slate-700 shrink-0" title="Radially explode every part so hidden internal parts can be clicked">
                Explode all
              </span>
              <input
                type="range"
                min={0}
                max={2}
                step={0.05}
                value={pick3dControls.pickExplodeFactor}
                onChange={(e) => pick3dControls.onChangePickExplode(parseFloat(e.target.value))}
                aria-label="Explode all parts for picking"
                className="flex-1 h-1.5 accent-orange-500 cursor-pointer"
              />
              <span className="text-[10px] font-mono text-slate-600 w-8 text-right shrink-0">
                {Math.round(pick3dControls.pickExplodeFactor * 100)}%
              </span>
              {pick3dControls.pickExplodeFactor > 0 && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => pick3dControls.onChangePickExplode(0)}
                  className="!h-auto !px-1.5 !py-0.5 !text-[10px] shrink-0"
                  title="Reset parts back to assembled position"
                >
                  Reset
                </Button>
              )}
            </div>
            {pick3dControls.selectionLevel === 'identical' && (
              <label className="flex items-center gap-1.5 text-[10px] text-slate-600">
                <input
                  type="checkbox"
                  checked={pick3dControls.matchIdenticalByGeometry}
                  onChange={pick3dControls.onToggleMatchGeometry}
                />
                Match identical geometry (mesh) instead of Part No.
              </label>
            )}
          </div>
        </HUDSlot>
      )}

      {buildPlaybackMode && playbackCounterInfo && (
        <HUDSlot elevated={false}>
          <div className="space-y-1.5 max-w-md pointer-events-none">
            {buildOverlays.counter && (
              <div className="inline-block bg-[#0B2A4A] text-white px-3 py-1 rounded-md shadow text-xs font-bold">
                Step {playbackCounterInfo.stepNum}/{playbackCounterInfo.totalSteps} — Part{' '}
                {playbackCounterInfo.partNum}/{playbackCounterInfo.totalParts}
              </div>
            )}
            {buildOverlays.titleNote && playbackCounterInfo.step && (
              <div className="bg-white/95 border border-[#0B2A4A] rounded-lg px-3 py-2 shadow-sm text-xs">
                <div className="font-bold text-[#0B2A4A]">{playbackCounterInfo.step.title}</div>
                <div className="text-slate-600 mt-0.5">{playbackCounterInfo.step.notes}</div>
              </div>
            )}
            {unsequencedWarningCount > 0 && (
              <div className="bg-amber-50 border border-amber-300 text-amber-900 rounded px-2.5 py-1 text-[11px] font-semibold">
                Warning: {unsequencedWarningCount} parts were never sequenced.
              </div>
            )}
          </div>
        </HUDSlot>
      )}

      {!recordMode && !buildPlaybackMode && activeSub && (
        <HUDSlot elevated={false}>
          <div className="bg-white/95 border border-[var(--color-brand)] rounded-lg px-3 py-2 shadow-sm text-xs max-w-sm">
            <div className="font-bold text-[var(--color-brand)]">
              Subassembly {activeSub.part_no} (Qty {activeSub.qty_per_top_level})
            </div>
            <div className="text-[var(--color-text-muted)] mt-0.5">
              Base part: <strong>{activeSub.base_part_no}</strong>
            </div>
          </div>
        </HUDSlot>
      )}

      {!recordMode && ((hiddenLeafIds?.size ?? 0) > 0 || isolatedLeafIds) && (
        <HUDSlot elevated={false}>
          <div className="flex items-center gap-2 px-2.5 py-1 rounded bg-[#0B2A4A]/90 text-white text-xs shadow">
            <span>
              {isolatedLeafIds ? `Isolated (${isolatedLeafIds.size})` : `${hiddenLeafIds?.size} hidden`}
            </span>
            <button
              type="button"
              onClick={onShowAll}
              className="px-1.5 py-0.5 rounded bg-white text-[var(--color-brand)] font-semibold hover:bg-slate-100 text-[11px] cursor-pointer"
            >
              Show all (U)
            </button>
          </div>
        </HUDSlot>
      )}
    </>
  );
}

interface HudTopCenterProps {
  recordMode: boolean;
  buildPlaybackMode: boolean;
  activeStepIdx?: number | null;
  locateStepIdx: number | null;
  locateStepTitle: string | null;
  locatePartLabel?: string | null;
  onSetEditMode: () => void;
  onSetRecordMode: () => void;
  onSetPlaybackMode: () => void;
  onGoToLocatedStep: () => void;
  onClearLocate?: () => void;
}

export function HudTopCenter({
  recordMode,
  buildPlaybackMode,
  activeStepIdx,
  locateStepIdx,
  locateStepTitle,
  locatePartLabel,
  onSetEditMode,
  onSetRecordMode,
  onSetPlaybackMode,
  onGoToLocatedStep,
  onClearLocate,
}: HudTopCenterProps) {
  return (
    <>
      <HUDSlot elevated={false}>
        <div
          className="workbench-canvas-mode-bar in-hud"
          role="group"
          aria-label="3D interaction mode"
          data-testid="canvas-mode-bar"
        >
          <button
            type="button"
            data-testid="canvas-mode-edit"
            aria-pressed={!buildPlaybackMode && !recordMode}
            onClick={onSetEditMode}
            title="Inspect and edit steps; double-click or press F to fit a part"
          >
            Steps
          </button>
          <button
            type="button"
            data-testid="canvas-mode-record"
            aria-pressed={!buildPlaybackMode && recordMode}
            onClick={onSetRecordMode}
            className={!buildPlaybackMode && recordMode ? '!bg-orange-500 !text-white' : ''}
            title="Toggle 3D clicking to add parts into the active step"
          >
            {recordMode && !buildPlaybackMode ? 'Pick 3D: On' : 'Pick 3D'}
          </button>
          <button
            type="button"
            data-testid="canvas-mode-playback"
            aria-pressed={buildPlaybackMode}
            onClick={onSetPlaybackMode}
            title="Play through the assembly sequence"
          >
            {buildPlaybackMode ? 'Exit playback' : 'Playback'}
          </button>
        </div>
      </HUDSlot>

      {(locateStepIdx != null || locatePartLabel) && (
        <HUDSlot elevated={false}>
          <div className="flex items-center gap-2 px-3 py-1 rounded-full border border-orange-400 bg-orange-50/95 text-orange-950 text-xs font-semibold shadow-sm ring-1 ring-orange-300/60">
            <span className="w-2 h-2 rounded-full bg-orange-400 shrink-0" aria-hidden="true" />
            <span className="truncate max-w-[280px]">
              {locatePartLabel ? `${locatePartLabel} · ` : ''}
              {locateStepTitle ? locateStepTitle : 'Not assigned to a step'}
            </span>
            {locateStepIdx != null && activeStepIdx !== locateStepIdx && (
              <button
                type="button"
                onClick={onGoToLocatedStep}
                className="ml-0.5 px-2 py-0.5 rounded bg-orange-500 text-white font-bold hover:bg-orange-600 text-[10px] transition-colors shrink-0"
                title="Jump to that step"
              >
                Go to Step {locateStepIdx + 1}
              </button>
            )}
            {onClearLocate && (
              <button
                type="button"
                onClick={onClearLocate}
                className="ml-0.5 px-1 rounded text-orange-700 hover:bg-orange-200/70 font-bold text-xs leading-none"
                title="Clear highlight"
                aria-label="Clear located part highlight"
              >
                ×
              </button>
            )}
          </div>
        </HUDSlot>
      )}
    </>
  );
}
