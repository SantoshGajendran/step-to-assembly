import React, { useState } from 'react';
import { Copy } from 'lucide-react';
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
import { Button, Input, ModalShell, Select } from './ui';

export interface ProjectSettingsModalProps {
  result: ImportResult;
  settingsSection: 'document' | 'assembly' | 'sequence' | 'advanced';
  dirty: boolean;
  onChangeSection: (sec: 'document' | 'assembly' | 'sequence' | 'advanced') => void;
  onUpdateSettings: (patch: Partial<ProjectSettings>) => void;
  onRotateUpAxis: (nextAxis: UpAxisChoice) => void;
  onRecomputeDirections: () => void;
  onOpenBomMetaModal: () => void;
  onSetImportError?: (msg: string) => void;
  onCopyDiagnostics: () => void;
  onSaveProject: () => Promise<boolean | string>;
  onClose: () => void;
}

export const ProjectSettingsModal: React.FC<ProjectSettingsModalProps> = ({
  result,
  settingsSection,
  dirty,
  onChangeSection,
  onUpdateSettings,
  onRotateUpAxis,
  onRecomputeDirections,
  onOpenBomMetaModal,
  onCopyDiagnostics,
  onSaveProject,
  onClose,
}) => {
  const [logoError, setLogoError] = useState<string | null>(null);

  return (
    <ModalShell
      title="Project settings"
      onClose={onClose}
      closeLabel="Close"
      maxWidthClass="max-w-xl"
      bodyClassName="p-4 overflow-y-auto flex-1 text-xs space-y-3"
      footer={
        <div className="flex items-center justify-end gap-2 w-full text-xs">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button
            variant="primary"
            onClick={async () => {
              if (dirty) {
                const ok = await onSaveProject();
                if (!ok) return;
              }
              onClose();
            }}
          >
            Save &amp; close
          </Button>
        </div>
      }
    >
      <nav className="flex gap-1 border-b border-[var(--color-border)]" aria-label="Project settings sections">
        {([
          ['document', 'Document'],
          ['assembly', 'Model'],
          ['sequence', 'Steps'],
          ['advanced', 'Advanced'],
        ] as const).map(([section, label]) => (
          <button
            key={section}
            type="button"
            aria-current={settingsSection === section ? 'page' : undefined}
            onClick={() => onChangeSection(section)}
            className={`min-h-9 border-b-2 px-3 font-semibold cursor-pointer transition-colors ${
              settingsSection === section
                ? 'border-[var(--color-brand)] text-[var(--color-brand)]'
                : 'border-transparent text-[var(--color-text-subtle)] hover:text-[var(--color-brand)]'
            }`}
          >
            {label}
          </button>
        ))}
      </nav>

      {settingsSection === 'assembly' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Up direction</span>
            <Select
              value={result.settings.up_axis}
              onChange={(e) => onRotateUpAxis(e.target.value as UpAxisChoice)}
              className="w-44"
            >
              <option value="+Y">+Y Up (Default)</option>
              <option value="+Z">+Z Up (CAD Standard)</option>
              <option value="-Y">-Y Up</option>
              <option value="-Z">-Z Up</option>
            </Select>
          </label>

          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Units</span>
            <Select
              value={result.settings.units}
              onChange={(e) => onUpdateSettings({ units: e.target.value as UnitChoice })}
              className="w-44"
            >
              <option value="mm">mm (Millimeters)</option>
              <option value="inch">in (Inches)</option>
              <option value="m">m (Meters)</option>
            </Select>
          </label>
        </div>
      )}

      {settingsSection === 'document' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Page size</span>
            <Select
              value={result.settings.page_size}
              onChange={(e) => onUpdateSettings({ page_size: e.target.value as 'A3' | 'A4' })}
              className="w-52"
            >
              <option value="A3">A3 Landscape (420×297 mm)</option>
              <option value="A4">A4 Landscape (297×210 mm)</option>
            </Select>
          </label>

          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Title</span>
            <Input
              value={result.settings.assembly_name_override ?? ''}
              placeholder="Use project name"
              onChange={(e) => onUpdateSettings({ assembly_name_override: e.target.value || null })}
              containerClassName="w-52"
            />
          </label>

          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Company name</span>
            <Input
              value={result.settings.company_name ?? ''}
              placeholder="Optional"
              onChange={(e) => onUpdateSettings({ company_name: e.target.value || null })}
              containerClassName="w-52"
            />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1">
              <span className="text-[var(--color-text-muted)] font-medium">Document number</span>
              <Input
                value={result.settings.doc_number ?? ''}
                placeholder="Optional"
                onChange={(e) => onUpdateSettings({ doc_number: e.target.value || null })}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-[var(--color-text-muted)] font-medium">Version</span>
              <Input
                value={result.settings.revision ?? ''}
                placeholder="e.g. Rev B"
                onChange={(e) => onUpdateSettings({ revision: e.target.value || null })}
              />
            </label>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[var(--color-text-muted)] font-medium">
                Company logo (PNG/JPEG, max 256 KB)
              </span>
              <div className="flex items-center gap-1.5">
                {result.settings.logo_data_uri && (
                  <>
                    <img
                      src={result.settings.logo_data_uri}
                      alt="Uploaded logo preview"
                      className="h-7 w-auto max-w-16 object-contain rounded border border-[var(--color-border)] bg-white p-0.5"
                    />
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setLogoError(null);
                        onUpdateSettings({ logo_data_uri: null });
                      }}
                    >
                      Remove
                    </Button>
                  </>
                )}
                <label className="ui-btn ui-btn-secondary ui-btn-sm cursor-pointer">
                  {result.settings.logo_data_uri ? 'Replace logo' : 'Upload logo'}
                  <input
                    type="file"
                    accept="image/png,image/jpeg"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.target.value = '';
                      if (!f) return;
                      setLogoError(null);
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
                          setLogoError('Logo rejected. Use a PNG or JPEG file up to 256 KB.');
                        }
                      };
                      reader.readAsDataURL(f);
                    }}
                  />
                </label>
              </div>
            </div>
            {logoError && (
              <div className="p-2 rounded-lg border border-[var(--color-danger-border)] bg-[var(--color-danger-soft)] text-[var(--color-danger)] text-[11px]">
                {logoError}
              </div>
            )}
          </div>

          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Language</span>
            <Select
              value={result.settings.export_language ?? 'en'}
              onChange={(e) => onUpdateSettings({ export_language: e.target.value as ExportLanguage })}
              className="w-52"
            >
              <option value="en">English (en)</option>
              <option value="de">Deutsch (de)</option>
              <option value="fr">Français (fr)</option>
              <option value="es">Español (es)</option>
              <option value="ta">தமிழ் (ta)</option>
              <option value="ja">日本語 (ja)</option>
            </Select>
          </label>

          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Black &amp; white print</span>
            <input
              type="checkbox"
              checked={!!result.settings.monochrome_print}
              onChange={(e) => onUpdateSettings({ monochrome_print: e.target.checked })}
              className="accent-[var(--color-brand)] w-4 h-4 cursor-pointer"
            />
          </label>

          <div className="pt-1 border-t border-[var(--color-border)]">
            <Button
              variant="secondary"
              size="sm"
              onClick={async () => {
                if (dirty) {
                  const ok = await onSaveProject();
                  if (!ok) return;
                }
                onClose();
                onOpenBomMetaModal();
              }}
            >
              Edit parts &amp; roles
            </Button>
          </div>
        </div>
      )}

      {settingsSection === 'sequence' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Default order</span>
            <Select
              value={result.settings.sequence_strategy ?? 'auto'}
              onChange={(e) =>
                onUpdateSettings({ sequence_strategy: e.target.value as SequenceStrategyChoice })
              }
              className="w-56"
            >
              {SEQUENCE_STRATEGIES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Product type</span>
            <Select
              value={result.settings.category_profile ?? 'generic'}
              onChange={(e) =>
                onUpdateSettings({ category_profile: e.target.value as CategoryProfileChoice })
              }
              className="w-56"
            >
              {CATEGORY_PROFILES.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Fastener order</span>
            <Select
              value={result.settings.fastener_order ?? 'after_host'}
              onChange={(e) =>
                onUpdateSettings({ fastener_order: e.target.value as 'after_host' | 'batch_end' })
              }
              className="w-56"
            >
              {FASTENER_ORDER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Contact gap (mm)</span>
            <Input
              type="number"
              min={0.2}
              max={20}
              step={0.5}
              value={result.settings.tolerance_mm}
              onChange={(e) =>
                onUpdateSettings({ tolerance_mm: Math.max(0.2, parseFloat(e.target.value) || 2.0) })
              }
              containerClassName="w-24"
            />
          </label>
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Max parts per step</span>
            <Input
              type="number"
              min={1}
              max={30}
              value={result.settings.max_parts_per_step}
              onChange={(e) =>
                onUpdateSettings({ max_parts_per_step: Math.max(1, parseInt(e.target.value, 10) || 8) })
              }
              containerClassName="w-24"
            />
          </label>
          <Button variant="secondary" className="w-full" onClick={onRecomputeDirections}>
            Recalculate insert directions
          </Button>
        </div>
      )}

      {settingsSection === 'advanced' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-muted)] font-medium">Lock camera across steps</span>
            <input
              type="checkbox"
              checked={result.settings.lock_camera}
              onChange={(e) => onUpdateSettings({ lock_camera: e.target.checked })}
              className="accent-[var(--color-brand)] w-4 h-4 cursor-pointer"
            />
          </label>
          <div className="pt-2 border-t border-[var(--color-border)] flex items-center justify-between gap-3">
            <span className="text-[var(--color-text-subtle)]">
              Copy technical details for troubleshooting.
            </span>
            <Button
              variant="secondary"
              size="sm"
              leftIcon={<Copy size={12} aria-hidden="true" />}
              onClick={onCopyDiagnostics}
            >
              Copy debug info
            </Button>
          </div>
        </div>
      )}
    </ModalShell>
  );
};
