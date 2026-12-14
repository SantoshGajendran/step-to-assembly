import React from 'react';
import { Box, Eye, FileSpreadsheet, FileText, Globe, Image, Package } from 'lucide-react';
import type { ExportReadinessReport } from '../types';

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
    <section className="flex items-center justify-between gap-2 px-3 py-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
      <div className="min-w-0">
        <h3 className="text-[12px] font-bold text-[#0B2A4A]">Live 2D sheet preview</h3>
        <p className="text-[11px] text-slate-500 truncate">Inspect sheet callouts beside 3D</p>
      </div>
      <button
        type="button"
        onClick={onToggleSheetPreview}
        aria-pressed={showSheetPreview}
        className="stage-secondary-action gap-1.5 shrink-0"
      >
        <Eye size={13} />
        {showSheetPreview ? 'Hide' : 'Preview'}
      </button>
    </section>

    <section className="stage-output-card">
      <div className="w-full flex items-start justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-1.5">
            <FileText size={14} className="text-[#3F7CCB]" />
            Instruction PDF
          </h3>
          <p>Printable step-by-step SOP sheets with callouts and BOM.</p>
        </div>
        <span
          className={`stage-status-chip shrink-0 ${
            stageExportReadiness?.ready
              ? 'complete'
              : stageExportReadiness?.can_export === false
              ? 'attention'
              : ''
          }`}
        >
          {stageExportReadinessLoading
            ? 'Checking…'
            : stageExportReadiness?.ready
            ? 'Ready'
            : stageExportReadiness?.can_export === false
            ? 'Blocked'
            : 'Check'}
        </span>
      </div>
      <button type="button" onClick={() => onOpenExportModal('static')} className="stage-primary-action w-full">
        Configure &amp; Export PDF
      </button>
    </section>

    <div>
      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1.5 px-0.5">
        Other formats
      </div>
      <div className="export-quick-grid">
        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[#0B2A4A]">
              <Box size={13} className="text-slate-500 shrink-0" />
              3D SOP PDF
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">Acrobat U3D model</p>
          </div>
          <button type="button" onClick={() => onOpenExportModal('3d')} className="stage-secondary-action w-full">
            Configure 3D
          </button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[#0B2A4A]">
              <FileSpreadsheet size={13} className="text-slate-500 shrink-0" />
              Bill of Materials
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">Excel workbook</p>
          </div>
          <button type="button" onClick={() => onDownloadExport('bom')} className="stage-secondary-action w-full">
            BOM (.xlsx)
          </button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[#0B2A4A]">
              <Image size={13} className="text-slate-500 shrink-0" />
              PNG Sheets
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">Rendered pages</p>
          </div>
          <button type="button" onClick={() => onDownloadExport('pngs')} className="stage-secondary-action w-full">
            PNGs (.zip)
          </button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[#0B2A4A]">
              <Globe size={13} className="text-slate-500 shrink-0" />
              Web 3D Viewer
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">Standalone HTML</p>
          </div>
          <button type="button" onClick={() => onDownloadExport('interactive-html')} className="stage-secondary-action w-full">
            3D HTML
          </button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[#0B2A4A]">
              <Image size={13} className="text-slate-500 shrink-0" />
              3D Snapshot
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">Current viewport</p>
          </div>
          <button type="button" onClick={onExport3dPng} className="stage-secondary-action w-full">
            3D PNG
          </button>
        </div>

        <div className="export-quick-tile">
          <div>
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-[#0B2A4A]">
              <Package size={13} className="text-slate-500 shrink-0" />
              Project Archive
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">Portable bundle</p>
          </div>
          <button type="button" onClick={() => onDownloadExport('bundle')} className="stage-secondary-action w-full">
            .stepasm
          </button>
        </div>
      </div>
    </div>

    {stageExportReadinessError ? (
      <div className="stage-empty-state" role="alert">
        <strong>Could not check export readiness.</strong>
        <span>{stageExportReadinessError}</span>
        <button type="button" onClick={onRetryReadiness} className="stage-secondary-action mt-2">
          Retry readiness check
        </button>
      </div>
    ) : stageExportReadinessLoading ? (
      <div className="stage-empty-state" role="status">
        Checking export readiness for this build…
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
            {stageExportReadiness.sequenced_leaf_count}/{stageExportReadiness.active_leaf_count} parts sequenced
          </span>
        </div>
        {(stageExportReadiness.blockers ?? []).map((blocker, index) => (
          <p key={`blocker-${index}`}>Blocker: {blocker}</p>
        ))}
        {stageExportReadiness.unsequenced_leaf_ids.length > 0 && (
          <p>{stageExportReadiness.unsequenced_leaf_ids.length} unsequenced part(s).</p>
        )}
        {stageExportReadiness.collision_warning_steps.length > 0 && (
          <p>{stageExportReadiness.collision_warning_steps.length} step(s) have clearance warnings.</p>
        )}
        {stageExportReadiness.unchecked_steps.length > 0 && (
          <p>{stageExportReadiness.unchecked_steps.length} step(s) need fresh validation.</p>
        )}
        <p>Warnings and acknowledgements are handled in PDF options before export.</p>
      </div>
    ) : null}
  </div>
);
