import React from 'react';
import { Box, Eye, FileSpreadsheet, FileText, Globe, Image, Package } from 'lucide-react';
import type { ExportReadinessReport } from '../types';
import { Badge, Button } from './ui';

export interface ExportStagePanelProps {
  showSheetPreview: boolean;
  stageExportReadiness: ExportReadinessReport | null;
  stageExportReadinessError: string | null;
  stageExportReadinessLoading: boolean;
  onToggleSheetPreview: () => void;
  onOpenExportModal: (mode: 'static' | '3d') => void;
  onDownloadExport: (kind: 'bom' | 'pngs' | 'interactive-html' | 'bundle') => void;
  onExport3dPng: () => void;
  onRetryReadiness: () => void;
}

export const ExportStagePanel: React.FC<ExportStagePanelProps> = ({
  showSheetPreview,
  stageExportReadiness,
  stageExportReadinessError,
  stageExportReadinessLoading,
  onToggleSheetPreview,
  onOpenExportModal,
  onDownloadExport,
  onExport3dPng,
  onRetryReadiness,
}) => (
  <div className="stage-panel-content flex-1 overflow-auto space-y-3">
    <section className="flex items-center justify-between gap-2 px-3 py-2.5 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-subtle)]">
      <div className="min-w-0">
        <h3 className="text-[12px] font-bold text-[var(--color-brand)]">Live page preview</h3>
        <p className="text-[11px] text-[var(--color-text-subtle)] truncate">Preview sheets beside 3D view</p>
      </div>
      <Button
        variant="secondary"
        size="sm"
        leftIcon={<Eye size={13} aria-hidden="true" />}
        aria-pressed={showSheetPreview}
        onClick={onToggleSheetPreview}
      >
        {showSheetPreview ? 'Hide' : 'Preview'}
      </Button>
    </section>

    <section className="stage-output-card">
      <div className="w-full flex items-start justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-1.5">
            <FileText size={14} className="text-[var(--color-accent)]" aria-hidden="true" />
            Instruction PDF
          </h3>
          <p>Printable step-by-step instructions with callouts and parts list.</p>
        </div>
        <Badge
          tone={
            stageExportReadiness?.ready
              ? 'success'
              : stageExportReadiness?.can_export === false
              ? 'warning'
              : 'neutral'
          }
          className="shrink-0"
        >
          {stageExportReadinessLoading
            ? 'Checking...'
            : stageExportReadiness?.ready
            ? 'Ready'
            : stageExportReadiness?.can_export === false
            ? 'Blocked'
            : 'Check'}
        </Badge>
      </div>
      <Button variant="primary" className="w-full" onClick={() => onOpenExportModal('static')}>
        Export PDF
      </Button>
    </section>

    <div>
      <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--color-text-subtle)] mb-1.5 px-0.5">
        Other formats
      </div>
      <div className="export-quick-grid">
        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[var(--color-brand)]">
              <Box size={13} className="text-[var(--color-text-subtle)] shrink-0" aria-hidden="true" />
              3D PDF
            </div>
            <p className="text-[10px] text-[var(--color-text-subtle)] mt-0.5">Interactive model</p>
          </div>
          <Button variant="secondary" size="sm" className="w-full" onClick={() => onOpenExportModal('3d')}>
            Export 3D
          </Button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[var(--color-brand)]">
              <FileSpreadsheet size={13} className="text-[var(--color-text-subtle)] shrink-0" aria-hidden="true" />
              Parts list
            </div>
            <p className="text-[10px] text-[var(--color-text-subtle)] mt-0.5">Excel workbook</p>
          </div>
          <Button variant="secondary" size="sm" className="w-full" onClick={() => onDownloadExport('bom')}>
            Excel (.xlsx)
          </Button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[var(--color-brand)]">
              <Image size={13} className="text-[var(--color-text-subtle)] shrink-0" aria-hidden="true" />
              Page images
            </div>
            <p className="text-[10px] text-[var(--color-text-subtle)] mt-0.5">PNG archive</p>
          </div>
          <Button variant="secondary" size="sm" className="w-full" onClick={() => onDownloadExport('pngs')}>
            Images (.zip)
          </Button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[var(--color-brand)]">
              <Globe size={13} className="text-[var(--color-text-subtle)] shrink-0" aria-hidden="true" />
              Web 3D view
            </div>
            <p className="text-[10px] text-[var(--color-text-subtle)] mt-0.5">Standalone HTML</p>
          </div>
          <Button variant="secondary" size="sm" className="w-full" onClick={() => onDownloadExport('interactive-html')}>
            3D HTML
          </Button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[var(--color-brand)]">
              <Image size={13} className="text-[var(--color-text-subtle)] shrink-0" aria-hidden="true" />
              3D snapshot
            </div>
            <p className="text-[10px] text-[var(--color-text-subtle)] mt-0.5">Current view</p>
          </div>
          <Button variant="secondary" size="sm" className="w-full" onClick={onExport3dPng}>
            Save PNG
          </Button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[var(--color-brand)]">
              <Package size={13} className="text-[var(--color-text-subtle)] shrink-0" aria-hidden="true" />
              Project backup
            </div>
            <p className="text-[10px] text-[var(--color-text-subtle)] mt-0.5">Portable archive</p>
          </div>
          <Button variant="secondary" size="sm" className="w-full" onClick={() => onDownloadExport('bundle')}>
            .stepasm
          </Button>
        </div>
      </div>
    </div>

    {stageExportReadinessError ? (
      <div className="stage-empty-state" role="alert">
        <strong>Could not check export readiness.</strong>
        <span>{stageExportReadinessError}</span>
        <Button variant="secondary" size="sm" onClick={onRetryReadiness} className="mt-2">
          Retry check
        </Button>
      </div>
    ) : stageExportReadinessLoading ? (
      <div className="stage-empty-state" role="status">
        Checking export readiness...
      </div>
    ) : stageExportReadiness ? (
      <div
        className={`stage-readiness-card ${
          stageExportReadiness.can_export === false
            ? 'blocked'
            : stageExportReadiness.ready
            ? 'ready'
            : 'warning'
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <strong>
            {stageExportReadiness.can_export === false
              ? 'Export blocked'
              : stageExportReadiness.ready
              ? 'Ready to export'
              : 'Review before export'}
          </strong>
          <span>
            {stageExportReadiness.sequenced_leaf_count}/{stageExportReadiness.active_leaf_count} parts
          </span>
        </div>
        {(stageExportReadiness.blockers ?? []).map((blocker, index) => (
          <p key={`blocker-${index}`}>Blocker: {blocker}</p>
        ))}
        {stageExportReadiness.unsequenced_leaf_ids.length > 0 && (
          <p>{stageExportReadiness.unsequenced_leaf_ids.length} part(s) not in a step.</p>
        )}
        {stageExportReadiness.collision_warning_steps.length > 0 && (
          <p>{stageExportReadiness.collision_warning_steps.length} step(s) have clearance warnings.</p>
        )}
        {stageExportReadiness.unchecked_steps.length > 0 && (
          <p>{stageExportReadiness.unchecked_steps.length} step(s) need fresh checks.</p>
        )}
      </div>
    ) : null}
  </div>
);
