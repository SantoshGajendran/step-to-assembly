import React from 'react';
import { Copy, X } from 'lucide-react';
import {
  CATEGORY_PROFILES,
  FASTENER_ORDER_OPTIONS,
  SEQUENCE_STRATEGIES,
} from '../constants/strategies';
import type {
  CategoryProfileChoice,
  ExportLanguage,
  ImportResult,
  ProjectSettings,
  SequenceStrategyChoice,
  UnitChoice,
  UpAxisChoice,
} from '../types';

export interface ProjectSettingsModalProps {
  result: ImportResult;
  settingsSection: 'document' | 'assembly' | 'sequence' | 'advanced';
  advancedMode: boolean;
  dirty: boolean;
  onChangeSection: (sec: 'document' | 'assembly' | 'sequence' | 'advanced') => void;
  onToggleAdvancedMode: (next: boolean) => void;
  onUpdateSettings: (patch: Partial<ProjectSettings>) => void;
  onRotateUpAxis: (nextAxis: UpAxisChoice) => void;
  onRecomputeDirections: () => void;
  onOpenBomMetaModal: () => void;
  onSetImportError: (msg: string) => void;
  onCopyDiagnostics: () => void;
  onSaveProject: () => Promise<boolean | string>;
  onClose: () => void;
}

export const ProjectSettingsModal: React.FC<ProjectSettingsModalProps> = ({
  result,
  settingsSection,
  advancedMode,
  dirty,
  onChangeSection,
  onToggleAdvancedMode,
  onUpdateSettings,
  onRotateUpAxis,
  onRecomputeDirections,
  onOpenBomMetaModal,
  onSetImportError,
  onCopyDiagnostics,
  onSaveProject,
  onClose,
}) => (
  <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="project-settings-title"
      className="bg-white rounded-lg border border-slate-200 shadow-xl w-[min(560px,calc(100vw-24px))] max-h-[90vh] overflow-y-auto p-4 text-xs space-y-3"
    >
      <div className="flex items-center justify-between border-b border-slate-200 pb-2.5">
        <span id="project-settings-title" className="font-bold text-sm text-[#0B2A4A]">
          Project Settings
        </span>
        <button
          type="button"
          onClick={onClose}
          className="p-1 rounded hover:bg-slate-100 text-slate-500"
          aria-label="Close"
        >
          <X size={15} />
        </button>
      </div>

      <nav className="flex gap-1 border-b border-slate-200" aria-label="Project settings sections">
        {([
          ['document', 'Document'],
          ['assembly', 'Assembly'],
          ['sequence', 'Sequence'],
          ['advanced', 'Advanced'],
        ] as const).map(([section, label]) => (
          <button
            key={section}
            type="button"
            aria-current={settingsSection === section ? 'page' : undefined}
            onClick={() => onChangeSection(section)}
            className={`min-h-9 border-b-2 px-3 font-semibold ${
              settingsSection === section
                ? 'border-[#0B2A4A] text-[#0B2A4A]'
                : 'border-transparent text-slate-500 hover:text-[#0B2A4A]'
            }`}
          >
            {label}
          </button>
        ))}
      </nav>

      {settingsSection === 'assembly' && (
        <>
          <label className="flex items-center justify-between">
            <span>Up-Axis (Canonical Rotation)</span>
            <select
              value={result.settings.up_axis}
              onChange={(e) => onRotateUpAxis(e.target.value as UpAxisChoice)}
              className="border border-slate-300 rounded px-2 py-1"
            >
              <option value="+Y">+Y Up (Default)</option>
              <option value="+Z">+Z Up (CAD Standard)</option>
              <option value="-Y">-Y Up</option>
              <option value="-Z">-Z Up</option>
            </select>
          </label>

          <label className="flex items-center justify-between">
            <span>Display Units (canonical mm)</span>
            <select
              value={result.settings.units}
              onChange={(e) => onUpdateSettings({ units: e.target.value as UnitChoice })}
              className="border border-slate-300 rounded px-2 py-1 w-32"
            >
              <option value="mm">mm (Millimeters)</option>
              <option value="inch">inch (Inches)</option>
              <option value="m">m (Meters)</option>
            </select>
          </label>
        </>
      )}

      {settingsSection === 'document' && (
        <>
          <label className="flex items-center justify-between">
            <span>Page Size</span>
            <select
              value={result.settings.page_size}
              onChange={(e) => onUpdateSettings({ page_size: e.target.value as 'A3' | 'A4' })}
              className="border border-slate-300 rounded px-2 py-1"
            >
              <option value="A3">A3 Landscape (420×297 mm)</option>
              <option value="A4">A4 Landscape (297×210 mm)</option>
            </select>
          </label>

          <label className="flex items-center justify-between">
            <span>Assembly Title</span>
            <input
              type="text"
              value={result.settings.assembly_name_override ?? ''}
              placeholder={result.raw_assembly_name ?? result.assembly_name}
              onChange={(e) => onUpdateSettings({ assembly_name_override: e.target.value || null })}
              className="border border-slate-300 rounded px-2 py-1 w-48"
            />
          </label>

          <label className="flex items-center justify-between">
            <span>Company Name (Title Block)</span>
            <input
              type="text"
              value={result.settings.company_name ?? ''}
              placeholder="Optional"
              onChange={(e) => onUpdateSettings({ company_name: e.target.value || null })}
              className="border border-slate-300 rounded px-2 py-1 w-48"
            />
          </label>

          <div className="grid grid-cols-2 gap-2">
            <label className="flex flex-col gap-0.5">
              <span>Doc No. (D3)</span>
              <input
                type="text"
                value={result.settings.doc_number ?? ''}
                placeholder="e.g. WI-3400"
                onChange={(e) => onUpdateSettings({ doc_number: e.target.value || null })}
                className="border border-slate-300 rounded px-2 py-1"
              />
            </label>
            <label className="flex flex-col gap-0.5">
              <span>Revision</span>
              <input
                type="text"
                value={result.settings.revision ?? ''}
                placeholder="e.g. Rev B"
                onChange={(e) => onUpdateSettings({ revision: e.target.value || null })}
                className="border border-slate-300 rounded px-2 py-1"
              />
            </label>
          </div>

          <div className="flex items-center justify-between gap-2">
            <span>Company Logo (PNG/JPEG ≤256KB)</span>
            <div className="flex items-center gap-1.5">
              {result.settings.logo_data_uri && (
                <button
                  type="button"
                  onClick={() => onUpdateSettings({ logo_data_uri: null })}
                  className="px-2 py-0.5 rounded border border-slate-300 text-[10px] hover:bg-slate-50"
                >
                  Clear
                </button>
              )}
              <label className="px-2 py-1 rounded border border-slate-300 bg-slate-50 hover:bg-slate-100 cursor-pointer font-semibold text-[11px]">
                {result.settings.logo_data_uri ? 'Replace Logo' : 'Upload Logo'}
                <input
                  type="file"
                  accept="image/png,image/jpeg"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = '';
                    if (!f) return;
                    const reader = new FileReader();
                    reader.onload = async () => {
                      const dataUrl = String(reader.result || '');
                      const r = await fetch(`/api/project/${result.file_hash}/logo`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ data_url: dataUrl }),
                      });
                      if (r.ok) {
                        const d = await r.json();
                        onUpdateSettings({ logo_data_uri: d.logo_data_uri ?? null });
                      } else {
                        onSetImportError('Logo rejected (only PNG/JPEG up to 256 KB allowed).');
                      }
                    };
                    reader.readAsDataURL(f);
                  }}
                />
              </label>
            </div>
          </div>

          <label className="flex items-center justify-between">
            <span>Export Language (D5)</span>
            <select
              value={result.settings.export_language ?? 'en'}
              onChange={(e) => onUpdateSettings({ export_language: e.target.value as ExportLanguage })}
              className="border border-slate-300 rounded px-2 py-1 w-48"
            >
              <option value="en">English (en)</option>
              <option value="de">Deutsch (de)</option>
              <option value="fr">Français (fr)</option>
              <option value="es">Español (es)</option>
              <option value="ta">தமிழ் (ta)</option>
              <option value="ja">日本語 (ja)</option>
            </select>
          </label>

          <label className="flex items-center justify-between">
            <span>High-Contrast Monochrome Print (D3)</span>
            <input
              type="checkbox"
              checked={!!result.settings.monochrome_print}
              onChange={(e) => onUpdateSettings({ monochrome_print: e.target.checked })}
            />
          </label>

          <div className="pt-1">
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenBomMetaModal();
              }}
              className="px-2.5 py-1 rounded border border-slate-300 hover:bg-slate-50 font-semibold text-[#0B2A4A]"
            >
              Edit BOM Metadata (D2)
            </button>
          </div>
        </>
      )}

      {settingsSection === 'sequence' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between gap-3">
            <span>Default generation strategy</span>
            <select
              value={result.settings.sequence_strategy ?? 'auto'}
              onChange={(e) =>
                onUpdateSettings({ sequence_strategy: e.target.value as SequenceStrategyChoice })
              }
              className="max-w-56 border border-slate-300 rounded px-2 py-1"
            >
              {SEQUENCE_STRATEGIES.filter((s) => !s.isAdvanced).map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
              {advancedMode && (
                <optgroup label="Advanced">
                  {SEQUENCE_STRATEGIES.filter((s) => s.isAdvanced).map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          </label>
          <label className="flex items-center justify-between gap-3">
            <span>Part profile</span>
            <select
              value={result.settings.category_profile ?? 'generic'}
              onChange={(e) =>
                onUpdateSettings({ category_profile: e.target.value as CategoryProfileChoice })
              }
              className="max-w-56 border border-slate-300 rounded px-2 py-1"
            >
              {CATEGORY_PROFILES.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center justify-between gap-3">
            <span>Fastener placement</span>
            <select
              value={result.settings.fastener_order ?? 'after_host'}
              onChange={(e) =>
                onUpdateSettings({ fastener_order: e.target.value as 'after_host' | 'batch_end' })
              }
              className="max-w-56 border border-slate-300 rounded px-2 py-1"
            >
              {FASTENER_ORDER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center justify-between">
            <span>Contact tolerance (mm)</span>
            <input
              type="number"
              min={0.2}
              max={20}
              step={0.5}
              value={result.settings.tolerance_mm}
              onChange={(e) =>
                onUpdateSettings({ tolerance_mm: Math.max(0.2, parseFloat(e.target.value) || 2.0) })
              }
              className="border border-slate-300 rounded px-2 py-1 w-20"
            />
          </label>
          <label className="flex items-center justify-between">
            <span>Max parts per step</span>
            <input
              type="number"
              min={1}
              max={30}
              value={result.settings.max_parts_per_step}
              onChange={(e) =>
                onUpdateSettings({ max_parts_per_step: Math.max(1, parseInt(e.target.value, 10) || 8) })
              }
              className="border border-slate-300 rounded px-2 py-1 w-20"
            />
          </label>
          <button
            type="button"
            onClick={onRecomputeDirections}
            className="w-full min-h-9 rounded border border-slate-300 hover:bg-slate-50 font-semibold text-[#0B2A4A]"
          >
            Recompute directions (preserve overrides)
          </button>
        </div>
      )}

      {settingsSection === 'advanced' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between">
            <span>Lock camera across steps</span>
            <input
              type="checkbox"
              checked={result.settings.lock_camera}
              onChange={(e) => onUpdateSettings({ lock_camera: e.target.checked })}
            />
          </label>
          <label className="flex items-center justify-between">
            <span>Show advanced solver strategies &amp; diagnostics</span>
            <input
              type="checkbox"
              data-testid="workbench-mode-toggle"
              checked={advancedMode}
              onChange={(e) => onToggleAdvancedMode(e.target.checked)}
            />
          </label>
          <p className="text-slate-500">
            Advanced solver strategies, strategy score chips, and blocking-graph diagnostics appear when enabled.
          </p>
        </div>
      )}

      <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-200">
        <button
          type="button"
          onClick={onCopyDiagnostics}
          className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 text-slate-700 font-semibold flex items-center gap-1"
        >
          <Copy size={12} />
          Copy Diagnostics
        </button>
        <button
          type="button"
          onClick={async () => {
            if (dirty) await onSaveProject();
            onClose();
          }}
          className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
        >
          Save &amp; Close
        </button>
      </div>
    </div>
  </div>
);
