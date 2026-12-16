import React from 'react';
import type { AssemblyStep } from '../../types';

export interface Estimate3D {
  quality: 'low' | 'medium' | 'high';
  unique_triangles: number;
  instanced_triangles: number;
  estimated_size_mb: number;
  warning?: string | null;
}

export interface ThreeDPdfOptionsProps {
  scope3d: 'whole' | 'step' | 'all_steps';
  quality3d: 'low' | 'medium' | 'high';
  includeInstrPages: boolean;
  includeExplodedViews: boolean;
  activeStep: AssemblyStep | null;
  estimate: Estimate3D | null;
  onChangeScope3d: (scope: 'whole' | 'step' | 'all_steps') => void;
  onChangeQuality3d: (q: 'low' | 'medium' | 'high') => void;
  onChangeIncludeInstrPages: (checked: boolean) => void;
  onChangeIncludeExplodedViews: (checked: boolean) => void;
}

export const ThreeDPdfOptions: React.FC<ThreeDPdfOptionsProps> = ({
  scope3d,
  quality3d,
  includeInstrPages,
  includeExplodedViews,
  activeStep,
  estimate,
  onChangeScope3d,
  onChangeQuality3d,
  onChangeIncludeInstrPages,
  onChangeIncludeExplodedViews,
}) => (
  <div className="space-y-2.5">
    <div>
      <div className="font-semibold text-slate-700 mb-1">3D PDF Scope</div>
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => onChangeScope3d('whole')}
          className={`flex-1 py-1.5 rounded border font-semibold ${
            scope3d === 'whole' ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
          }`}
        >
          Whole Model
        </button>
        <button
          type="button"
          onClick={() => onChangeScope3d('step')}
          disabled={!activeStep}
          className={`flex-1 py-1.5 rounded border font-semibold disabled:opacity-40 ${
            scope3d === 'step' ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
          }`}
        >
          Selected Step
        </button>
        <button
          type="button"
          onClick={() => onChangeScope3d('all_steps')}
          className={`flex-1 py-1.5 rounded border font-semibold ${
            scope3d === 'all_steps' ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
          }`}
        >
          All Steps as Views
        </button>
      </div>
    </div>

    <div>
      <div className="flex items-center justify-between mb-1">
        <span className="font-semibold text-slate-700">Mesh Quality</span>
        {estimate && (
          <span className="text-[11px] text-slate-600">
            {estimate.instanced_triangles.toLocaleString()} tris • ~{estimate.estimated_size_mb} MB
          </span>
        )}
      </div>
      <div className="flex gap-2">
        {(['low', 'medium', 'high'] as const).map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => onChangeQuality3d(q)}
            className={`flex-1 py-1.5 rounded border font-semibold capitalize ${
              quality3d === q ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]' : 'bg-white border-slate-300'
            }`}
          >
            {q}
          </button>
        ))}
      </div>
      {estimate?.warning && (
        <div className="mt-1 text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-2 py-1">
          {estimate.warning}
        </div>
      )}
    </div>

    <div className="flex items-center justify-between gap-4 pt-0.5">
      <label className="flex items-center gap-1.5 text-slate-700">
        <input
          type="checkbox"
          checked={includeInstrPages}
          onChange={(e) => onChangeIncludeInstrPages(e.target.checked)}
        />
        Include instruction pages
      </label>
      <label className="flex items-center gap-1.5 text-slate-700">
        <input
          type="checkbox"
          checked={includeExplodedViews}
          onChange={(e) => onChangeIncludeExplodedViews(e.target.checked)}
        />
        Exploded step views
      </label>
    </div>

    <div className="text-[11px] text-slate-600 bg-slate-50 border border-slate-200 rounded px-2.5 py-1.5">
      Interactive U3D models open in Adobe Acrobat / Reader (use Views menu for step visibility &amp; exploded views).
    </div>
  </div>
);
