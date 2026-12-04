import React from 'react';
import {
  ChevronFirst,
  ChevronLast,
  ChevronLeft,
  ChevronRight,
  Pause,
  Play,
  Repeat,
  SkipBack,
  SkipForward,
} from 'lucide-react';
import type { AssemblyStep } from '../types';

export interface PlaybackOverlays {
  arrows: boolean;
  labels: boolean;
  titleNote: boolean;
  counter: boolean;
  autoFrame: boolean;
}

export const BuildPlaybackBar: React.FC<{
  steps: AssemblyStep[];
  mode: 'part' | 'step';
  cursor: number; // 0 = empty, max = completed
  maxCursor: number;
  isPlaying: boolean;
  speed: number;
  loop: boolean;
  overlays: PlaybackOverlays;
  stepBoundaries: number[]; // cursor indices where each step starts
  onChangeMode: (m: 'part' | 'step') => void;
  onChangeCursor: (c: number) => void;
  onTogglePlay: () => void;
  onPrevPart: () => void;
  onNextPart: () => void;
  onPrevStep: () => void;
  onNextStep: () => void;
  onChangeSpeed: (s: number) => void;
  onToggleLoop: () => void;
  onToggleOverlay: (k: keyof PlaybackOverlays) => void;
}> = ({
  steps,
  mode,
  cursor,
  maxCursor,
  isPlaying,
  speed,
  loop,
  overlays,
  stepBoundaries,
  onChangeMode,
  onChangeCursor,
  onTogglePlay,
  onPrevPart,
  onNextPart,
  onPrevStep,
  onNextStep,
  onChangeSpeed,
  onToggleLoop,
  onToggleOverlay,
}) => {
  return (
    <div className="bg-white border-t border-slate-200 px-3 py-2 space-y-1.5 shrink-0 text-xs">
      {/* Row 1: Transport + Scrub bar with step markers */}
      <div className="flex items-center gap-2">
        <div className="flex items-center gap-1 shrink-0">
          <button
            onClick={() => onChangeCursor(0)}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Empty scene (start)"
          >
            <ChevronFirst size={14} />
          </button>
          <button
            onClick={onPrevStep}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Previous step"
          >
            <SkipBack size={13} />
          </button>
          <button
            onClick={onPrevPart}
            disabled={mode === 'step'}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A] disabled:opacity-35"
            title={mode === 'step' ? 'Part stepping disabled in Step-by-step mode' : 'Previous part'}
          >
            <ChevronLeft size={14} />
          </button>
          <button
            onClick={onTogglePlay}
            className="p-1.5 rounded bg-[#0B2A4A] text-white hover:bg-[#133b66]"
            title={isPlaying ? 'Pause' : 'Play'}
          >
            {isPlaying ? <Pause size={14} /> : <Play size={14} />}
          </button>
          <button
            onClick={onNextPart}
            disabled={mode === 'step'}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A] disabled:opacity-35"
            title={mode === 'step' ? 'Part stepping disabled in Step-by-step mode' : 'Next part'}
          >
            <ChevronRight size={14} />
          </button>
          <button
            onClick={onNextStep}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Next step"
          >
            <SkipForward size={13} />
          </button>
          <button
            onClick={() => onChangeCursor(maxCursor)}
            className="p-1 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
            title="Skip to completed model"
          >
            <ChevronLast size={14} />
          </button>
        </div>

        {/* Scrub bar with step markers */}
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

        {/* Jump to step */}
        <select
          value=""
          onChange={(e) => {
            const idx = parseInt(e.target.value, 10);
            if (!Number.isNaN(idx)) {
              onChangeCursor(mode === 'step' ? idx : stepBoundaries[idx] ?? 0);
            }
          }}
          className="px-2 py-1 rounded border border-slate-300 bg-white text-[11px] font-semibold text-[#0B2A4A]"
        >
          <option value="">Jump to step...</option>
          {steps.map((s, idx) => (
            <option key={s.step_number} value={idx}>
              {s.title}
            </option>
          ))}
        </select>
      </div>

      {/* Row 2: Mode, Speed, Loop, Overlays */}
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-1.5">
          <div className="flex rounded border border-slate-300 overflow-hidden text-[11px] font-semibold">
            <button
              onClick={() => onChangeMode('part')}
              className={`px-2 py-0.5 ${mode === 'part' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700'}`}
            >
              Part by part
            </button>
            <button
              onClick={() => onChangeMode('step')}
              className={`px-2 py-0.5 ${mode === 'step' ? 'bg-[#0B2A4A] text-white' : 'bg-white text-slate-700'}`}
            >
              Step by step
            </button>
          </div>

          <select
            value={speed}
            onChange={(e) => onChangeSpeed(parseFloat(e.target.value))}
            aria-label="Playback speed"
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[11px] font-semibold"
          >
            {[0.25, 0.5, 1, 2, 4].map((sp) => (
              <option key={sp} value={sp}>
                {sp}x
              </option>
            ))}
          </select>

          <button
            onClick={onToggleLoop}
            className={`px-2 py-0.5 rounded border text-[11px] font-semibold flex items-center gap-1 ${
              loop ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            <Repeat size={11} />
            Loop
          </button>
        </div>

        <div className="flex items-center gap-1 text-[10px]">
          <span className="text-slate-500 font-semibold mr-1">Overlays:</span>
          {([
            ['arrows', 'Arrows'],
            ['labels', 'Labels'],
            ['titleNote', 'Title/Note'],
            ['counter', 'Counter'],
            ['autoFrame', 'Auto-frame'],
          ] as const).map(([k, lbl]) => (
            <button
              key={k}
              onClick={() => onToggleOverlay(k)}
              className={`px-1.5 py-0.5 rounded border font-semibold ${
                overlays[k]
                  ? 'bg-[#FBF3D5] border-[#0B2A4A] text-[#0B2A4A]'
                  : 'bg-white border-slate-300 text-slate-400'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};
