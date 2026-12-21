import React from 'react';
import {
  ChevronFirst,
  ChevronLast,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Pause,
  Play,
  Repeat,
  SkipBack,
  SkipForward,
} from 'lucide-react';
import type { AssemblyStep, PlaybackOverlays } from '../types';
import { DropdownMenu, Select } from './ui';

export interface TimelineTransportProps {
  steps: AssemblyStep[];
  playbackMode: boolean;
  onChangePlaybackMode: (enabled: boolean) => void;
  // Step scrub mode props
  activeStepIdx: number | null;
  isStepPlaying: boolean;
  explodeFactor: number;
  prevMode: 'grey' | 'transparent';
  onSelectStep: (idx: number | null) => void;
  onToggleStepPlay: () => void;
  onExplodeChange: (val: number) => void;
  onPrevModeChange: (mode: 'grey' | 'transparent') => void;
  // Build animation mode props
  buildModeType: 'part' | 'step';
  cursor: number;
  maxCursor: number;
  isBuildPlaying: boolean;
  speed: number;
  loop: boolean;
  overlays: PlaybackOverlays;
  stepBoundaries: number[];
  onChangeBuildModeType: (m: 'part' | 'step') => void;
  onChangeCursor: (c: number) => void;
  onToggleBuildPlay: () => void;
  onPrevPart: () => void;
  onNextPart: () => void;
  onPrevStep: () => void;
  onNextStep: () => void;
  onChangeSpeed: (s: number) => void;
  onToggleLoop: () => void;
  onToggleOverlay: (k: keyof PlaybackOverlays) => void;
}

export const TimelineTransport: React.FC<TimelineTransportProps> = ({
  steps,
  playbackMode,
  onChangePlaybackMode,
  activeStepIdx,
  isStepPlaying,
  explodeFactor,
  prevMode,
  onSelectStep,
  onToggleStepPlay,
  onExplodeChange,
  onPrevModeChange,
  buildModeType,
  cursor,
  maxCursor,
  isBuildPlaying,
  speed,
  loop,
  overlays,
  stepBoundaries,
  onChangeBuildModeType,
  onChangeCursor,
  onToggleBuildPlay,
  onPrevPart,
  onNextPart,
  onPrevStep,
  onNextStep,
  onChangeSpeed,
  onToggleLoop,
  onToggleOverlay,
}) => {
  if (steps.length === 0) return null;
  const cur = activeStepIdx ?? -1;

  if (!playbackMode) {
    return (
      <div className="h-14 bg-white border-t border-slate-200 px-3 flex items-center gap-3 shrink-0">
        <div className="flex rounded border border-slate-300 overflow-hidden text-[11px] font-semibold shrink-0">
          <button
            type="button"
            onClick={() => onChangePlaybackMode(false)}
            className="px-2 py-1 bg-[#0B2A4A] text-white"
            title="Step scrub & explode view"
          >
            Scrub
          </button>
          <button
            type="button"
            onClick={() => onChangePlaybackMode(true)}
            className="px-2 py-1 bg-white text-slate-700 hover:bg-slate-50"
            title="Switch to animated Build From Empty playback"
          >
            Animate
          </button>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => onSelectStep(cur <= 0 ? null : cur - 1)}
            className="p-1.5 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Previous step"
          >
            <ChevronLeft size={15} />
          </button>
          <button
            type="button"
            onClick={onToggleStepPlay}
            className="p-1.5 rounded bg-[#0B2A4A] text-white hover:bg-[#133b66]"
            title={isStepPlaying ? 'Pause' : 'Auto-advance steps'}
          >
            {isStepPlaying ? <Pause size={15} /> : <Play size={15} />}
          </button>
          <button
            type="button"
            onClick={() => onSelectStep(Math.min(steps.length - 1, cur + 1))}
            className="p-1.5 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Next step"
          >
            <ChevronRight size={15} />
          </button>
        </div>

        <div className="flex-1 flex items-center gap-1 overflow-x-auto py-1">
          <button
            type="button"
            onClick={() => onSelectStep(null)}
            className={`px-2 py-1 rounded text-[11px] font-semibold shrink-0 border ${
              activeStepIdx === null
                ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
            }`}
          >
            Overview
          </button>
          {steps.map((s, idx) => (
            <button
              key={s.step_number}
              type="button"
              onClick={() => onSelectStep(idx)}
              className={`px-2 py-1 rounded text-[11px] font-semibold shrink-0 border ${
                activeStepIdx === idx
                  ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                  : activeStepIdx !== null && idx < activeStepIdx
                  ? 'bg-slate-200 text-slate-700 border-slate-300'
                  : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
              }`}
              title={s.title}
            >
              S{s.step_number}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-3 text-xs shrink-0">
          <label className="flex items-center gap-1.5 text-slate-600">
            <span className="font-medium">Explode</span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={explodeFactor}
              onChange={(e) => onExplodeChange(parseFloat(e.target.value))}
              className="w-20 accent-[#E4572E]"
            />
          </label>
          <button
            type="button"
            onClick={() => onPrevModeChange(prevMode === 'grey' ? 'transparent' : 'grey')}
            className="px-2 py-1 rounded border border-[var(--color-border-strong)] text-[11px] font-semibold text-[var(--color-text-muted)] hover:bg-[var(--color-surface-subtle)] cursor-pointer"
          >
            Earlier: {prevMode === 'grey' ? 'Grey' : 'Ghost'}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-white border-t border-slate-200 px-3 py-2 space-y-1.5 shrink-0 text-xs">
      <div className="flex items-center gap-2">
        <div className="flex rounded border border-slate-300 overflow-hidden text-[11px] font-semibold shrink-0">
          <button
            type="button"
            onClick={() => onChangePlaybackMode(false)}
            className="px-2 py-1 bg-white text-slate-700 hover:bg-slate-50"
            title="Return to Step scrub & explode view"
          >
            Scrub
          </button>
          <button
            type="button"
            onClick={() => onChangePlaybackMode(true)}
            className="px-2 py-1 bg-[#0B2A4A] text-white"
            title="Animated Build From Empty playback"
          >
            Animate
          </button>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => onChangeCursor(0)}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Empty scene (start)"
          >
            <ChevronFirst size={14} />
          </button>
          <button
            type="button"
            onClick={onPrevStep}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Previous step"
          >
            <SkipBack size={13} />
          </button>
          <button
            type="button"
            onClick={onPrevPart}
            disabled={buildModeType === 'step'}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A] disabled:opacity-35"
            title={buildModeType === 'step' ? 'Part stepping disabled in Step-by-step mode' : 'Previous part'}
          >
            <ChevronLeft size={14} />
          </button>
          <button
            type="button"
            onClick={onToggleBuildPlay}
            className="p-1.5 rounded bg-[#0B2A4A] text-white hover:bg-[#133b66]"
            title={isBuildPlaying ? 'Pause' : 'Play'}
          >
            {isBuildPlaying ? <Pause size={14} /> : <Play size={14} />}
          </button>
          <button
            type="button"
            onClick={onNextPart}
            disabled={buildModeType === 'step'}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A] disabled:opacity-35"
            title={buildModeType === 'step' ? 'Part stepping disabled in Step-by-step mode' : 'Next part'}
          >
            <ChevronRight size={14} />
          </button>
          <button
            type="button"
            onClick={onNextStep}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Next step"
          >
            <SkipForward size={13} />
          </button>
          <button
            type="button"
            onClick={() => onChangeCursor(maxCursor)}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Skip to completed model"
          >
            <ChevronLast size={14} />
          </button>
        </div>

        <div className="relative flex-1 flex items-center h-6">
          <input
            type="range"
            min={0}
            max={Math.max(1, maxCursor)}
            step={0.05}
            value={cursor}
            onChange={(e) => onChangeCursor(parseFloat(e.target.value))}
            aria-label="Playback scrub"
            className="w-full accent-[#3F7CCB] z-10 relative"
          />
          {maxCursor > 0 &&
            stepBoundaries.map((b, idx) => (
              <div
                key={idx}
                className="absolute top-0 bottom-0 w-0.5 bg-[#0B2A4A]/35 pointer-events-none"
                style={{ left: `${(b / maxCursor) * 100}%` }}
                title={steps[idx]?.title}
              />
            ))}
        </div>

        <Select
          selectSize="sm"
          value=""
          aria-label="Jump to step"
          onChange={(e) => {
            const idx = parseInt(e.target.value, 10);
            if (!Number.isNaN(idx)) {
              onChangeCursor(buildModeType === 'step' ? idx : stepBoundaries[idx] ?? 0);
            }
          }}
          className="font-semibold text-[var(--color-brand)] max-w-[180px]"
        >
          <option value="">Jump to step...</option>
          {steps.map((s, idx) => (
            <option key={s.step_number} value={idx}>
              {s.title}
            </option>
          ))}
        </Select>
      </div>

      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-1.5">
          <div className="flex rounded border border-slate-300 overflow-hidden text-[11px] font-semibold">
            <button
              type="button"
              onClick={() => onChangeBuildModeType('part')}
              className={`px-2 py-0.5 ${buildModeType === 'part' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700'}`}
            >
              Part by part
            </button>
            <button
              type="button"
              onClick={() => onChangeBuildModeType('step')}
              className={`px-2 py-0.5 ${buildModeType === 'step' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700'}`}
            >
              Step by step
            </button>
          </div>

          <Select
            selectSize="sm"
            value={speed}
            onChange={(e) => onChangeSpeed(parseFloat(e.target.value))}
            aria-label="Playback speed"
            className="font-semibold w-[70px]"
          >
            {[0.25, 0.5, 1, 2, 4].map((sp) => (
              <option key={sp} value={sp}>
                {sp}x
              </option>
            ))}
          </Select>

          <button
            type="button"
            onClick={onToggleLoop}
            className={`px-2 py-0.5 rounded border text-[11px] font-semibold flex items-center gap-1 ${
              loop ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            <Repeat size={11} />
            Loop
          </button>
        </div>

        <DropdownMenu
          align="right"
          direction="up"
          triggerAriaLabel="Playback overlays"
          triggerClassName="ui-btn ui-btn-secondary ui-btn-sm"
          trigger={
            <>
              Overlays <ChevronUp size={12} aria-hidden="true" />
            </>
          }
        >
          {() => (
            <div className="p-1 space-y-0.5">
              {([
                ['arrows', 'Arrows'],
                ['labels', 'Labels'],
                ['titleNote', 'Title & note'],
                ['counter', 'Counter'],
                ['autoFrame', 'Auto-frame'],
              ] as const).map(([k, lbl]) => (
                <label
                  key={k}
                  className="flex items-center justify-between gap-3 px-2 py-1.5 rounded text-xs text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)] cursor-pointer"
                >
                  <span>{lbl}</span>
                  <input
                    type="checkbox"
                    checked={Boolean(overlays[k])}
                    onChange={() => onToggleOverlay(k)}
                    className="accent-[var(--color-brand)] cursor-pointer"
                  />
                </label>
              ))}
            </div>
          )}
        </DropdownMenu>
      </div>
    </div>
  );
};
