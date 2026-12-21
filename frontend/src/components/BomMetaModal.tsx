import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download, Search, Upload } from 'lucide-react';
import { previewBomImportFile } from '../api';
import type { AssemblyNode, ExtractedMetadata, ImportResult, PartMeta } from '../types';
import { pluralize } from '../utils/format';
import { Badge, Button, Input, ModalShell, Select } from './ui';

export interface BomInvalidRow {
  row: number;
  part_no: string;
  field: string;
  value: string;
  reason: string;
}

export interface BomDuplicateRow {
  row: number;
  first_row: number;
  part_no: string;
  reason: string;
}

export interface BomPreviewData {
  matched: Array<{ row?: number; csv_part_no: string; matched_part_no: string; role?: string | null }>;
  unmatched: Array<{ row?: number; part_no: string; reason: string }>;
  invalid?: BomInvalidRow[];
  duplicates?: BomDuplicateRow[];
  proposed_role_overrides: Record<string, 'base' | 'upright' | 'deck' | 'inner' | 'panel' | 'door' | 'fastener'>;
  proposed_part_metadata: Record<string, PartMeta>;
}

export interface BomMetaModalProps {
  result: ImportResult;
  dirty: boolean;
  onUpdateSettings: (patch: Partial<ImportResult['settings']>) => void;
  onSaveProject: () => Promise<boolean | string>;
  onSetSaveMsg: (msg: string) => void;
  onClose: () => void;
}

type RoleFilter = 'all' | 'edited' | 'auto';

const ROLE_LABELS: Record<string, string> = {
  base: 'Base',
  upright: 'Frame / Upright',
  deck: 'Shelf / Deck',
  inner: 'Inner part',
  panel: 'Panel / Cover',
  door: 'Door / Lid',
  fastener: 'Fastener',
};

function sanitizeCsvCell(raw: string | number | null | undefined): string {
  const s = String(raw ?? '');
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  if (/[",\n\r]/.test(safe)) return `"${safe.replace(/"/g, '""')}"`;
  return safe;
}

function formatDetectedRole(raw?: string | null): string {
  if (!raw) return '';
  const key = raw.toLowerCase();
  if (ROLE_LABELS[key]) return ROLE_LABELS[key];
  return raw.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

export const BomMetaModal: React.FC<BomMetaModalProps> = ({
  result,
  dirty,
  onUpdateSettings,
  onSaveProject,
  onSetSaveMsg,
  onClose,
}) => {
  const [bomPreviewData, setBomPreviewData] = useState<BomPreviewData | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<RoleFilter>('all');
  const [detectedByPart, setDetectedByPart] = useState<Record<string, string>>({});
  const [showPreviewDetails, setShowPreviewDetails] = useState(false);

  const initialSnapshotRef = useRef({
    role_overrides: { ...(result.settings.role_overrides ?? {}) },
    part_metadata: Object.fromEntries(
      Object.entries(result.settings.part_metadata ?? {}).map(([k, v]) => [k, { ...v }])
    ),
  });

  // Load backend-classified roles so each "Auto" option shows what was actually detected
  useEffect(() => {
    const ctrl = new AbortController();
    fetch(`/api/project/${result.file_hash}/part-classifications`, { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: { parts?: Array<{ part_no?: string; assembly_role?: string; part_type?: string }> } | null) => {
        if (!data || !Array.isArray(data.parts) || ctrl.signal.aborted) return;
        const next: Record<string, string> = {};
        for (const item of data.parts) {
          if (!item.part_no) continue;
          const label = item.assembly_role || item.part_type || '';
          if (label && label !== 'unknown' && label !== 'generic') {
            next[item.part_no] = label;
          }
        }
        setDetectedByPart(next);
      })
      .catch(() => {
        // Non-blocking enrichment; fallback to plain "Auto"
      });
    return () => ctrl.abort();
  }, [result.file_hash]);

  const extractedByPart = useMemo(() => {
    const map: Record<string, ExtractedMetadata> = {};
    const stack: AssemblyNode[] = result.tree ? [result.tree] : [];
    while (stack.length > 0) {
      const node = stack.pop()!;
      if (node.extracted_metadata) {
        if (node.part_no && !map[node.part_no]) map[node.part_no] = node.extracted_metadata;
        if (node.step_name && !map[node.step_name]) map[node.step_name] = node.extracted_metadata;
      }
      for (let i = node.children.length - 1; i >= 0; i -= 1) {
        stack.push(node.children[i]);
      }
    }
    return map;
  }, [result.tree]);

  const filteredBom = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const roleOverrides = result.settings.role_overrides ?? {};
    const partMeta = result.settings.part_metadata ?? {};
    return result.top_level_bom.filter((b) => {
      if (q && !b.part_no.toLowerCase().includes(q) && !b.step_name.toLowerCase().includes(q)) {
        return false;
      }
      const pm = partMeta[b.part_no];
      const hasEdit = Boolean(
        roleOverrides[b.part_no] || pm?.material || pm?.finish || pm?.vendor || pm?.make_or_buy
      );
      if (roleFilter === 'edited' && !hasEdit) return false;
      if (roleFilter === 'auto' && hasEdit) return false;
      return true;
    });
  }, [result.settings.part_metadata, result.settings.role_overrides, result.top_level_bom, roleFilter, searchQuery]);

  const editedCount = useMemo(() => {
    const roleOverrides = result.settings.role_overrides ?? {};
    const partMeta = result.settings.part_metadata ?? {};
    return result.top_level_bom.filter((b) => {
      const pm = partMeta[b.part_no];
      return Boolean(
        roleOverrides[b.part_no] || pm?.material || pm?.finish || pm?.vendor || pm?.make_or_buy
      );
    }).length;
  }, [result.settings.part_metadata, result.settings.role_overrides, result.top_level_bom]);

  const handleExportExcel = async () => {
    setImportError(null);
    setExporting(true);
    try {
      const res = await fetch(`/api/project/${result.file_hash}/parts-roles-template.xlsx`);
      if (!res.ok) {
        const d = await res.json().catch(() => null);
        throw new Error(d?.detail || `Export failed (HTTP ${res.status}).`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${result.assembly_name}_parts_roles.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      onSetSaveMsg('Exported Excel template with dropdowns');
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'Could not export Excel file.');
    } finally {
      setExporting(false);
    }
  };

  const handleClose = () => {
    setBomPreviewData(null);
    onClose();
  };

  const handleCancel = () => {
    onUpdateSettings({
      role_overrides: initialSnapshotRef.current.role_overrides,
      part_metadata: initialSnapshotRef.current.part_metadata,
    });
    handleClose();
  };

  const invalidRows = bomPreviewData?.invalid ?? [];
  const duplicateRows = bomPreviewData?.duplicates ?? [];
  const hasAnyWarning =
    invalidRows.length > 0 || duplicateRows.length > 0 || (bomPreviewData?.unmatched.length ?? 0) > 0;

  return (
    <ModalShell
      title="Parts & roles"
      subtitle={`${pluralize(result.top_level_bom.length, 'part')} · ${editedCount} edited`}
      onClose={handleClose}
      closeLabel="Close parts and roles"
      maxWidthClass="max-w-5xl"
      bodyClassName="p-4 flex-1 overflow-y-auto text-xs space-y-3 flex flex-col"
      headerActions={
        <div className="flex items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            loading={exporting}
            leftIcon={!exporting ? <Download size={13} aria-hidden="true" /> : undefined}
            onClick={() => void handleExportExcel()}
            title="Download editable Excel workbook with dropdowns and instructions"
          >
            Export Excel
          </Button>
          <label
            className={`ui-btn ui-btn-secondary ui-btn-sm cursor-pointer ${importing ? 'opacity-50 pointer-events-none' : ''}`}
            title="Import edited Excel (.xlsx) or CSV/TSV file"
          >
            <Upload size={13} aria-hidden="true" />
            {importing ? 'Checking...' : 'Import Excel / CSV'}
            <input
              type="file"
              accept=".csv,.tsv,.xlsx"
              className="hidden"
              onChange={async (e) => {
                const f = e.target.files?.[0];
                e.target.value = '';
                if (!f) return;
                setImportError(null);
                setImporting(true);
                setShowPreviewDetails(false);
                try {
                  const preview = await previewBomImportFile(result.file_hash, f);
                  const data = preview as unknown as BomPreviewData;
                  setBomPreviewData(data);
                  if ((data.invalid?.length ?? 0) > 0 || (data.duplicates?.length ?? 0) > 0 || data.unmatched.length > 0) {
                    setShowPreviewDetails(true);
                  }
                } catch (err) {
                  setImportError(err instanceof Error ? err.message : 'Could not read the uploaded file.');
                } finally {
                  setImporting(false);
                }
              }}
            />
          </label>
        </div>
      }
      footer={
        <>
          <span className="mr-auto text-[11px] text-[var(--color-text-subtle)]">
            Optional: Roles affect step order. Material, Finish, Vendor &amp; Source are used in exports.
          </span>
          <Button variant="secondary" onClick={handleCancel}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={async () => {
              if (dirty) await onSaveProject();
              handleClose();
            }}
          >
            Save &amp; close
          </Button>
        </>
      }
    >
      <div className="flex items-center justify-between gap-2 flex-wrap shrink-0">
        <div className="flex items-center gap-2 flex-wrap">
          <Input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            onClear={() => setSearchQuery('')}
            clearLabel="Clear search"
            aria-label="Search parts"
            placeholder="Search part number..."
            leftIcon={<Search size={13} />}
            containerClassName="w-60"
          />
          <Select
            aria-label="Filter parts"
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value as RoleFilter)}
            className="w-36"
          >
            <option value="all">All parts</option>
            <option value="edited">Edited only</option>
            <option value="auto">Auto only</option>
          </Select>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-[var(--color-text-subtle)]">
          <span>
            Showing <strong className="text-[var(--color-brand)]">{filteredBom.length}</strong> of{' '}
            {result.top_level_bom.length}
          </span>
        </div>
      </div>

      {importError && (
        <div className="p-2.5 rounded-lg border border-[var(--color-danger-border)] bg-[var(--color-danger-soft)] text-[var(--color-danger)] text-[11px] flex items-center gap-2 shrink-0">
          <AlertTriangle size={14} className="shrink-0" aria-hidden="true" />
          <span>{importError}</span>
        </div>
      )}

      {bomPreviewData && (
        <div
          className={`p-3 rounded-lg border text-[11px] space-y-2 shrink-0 ${
            hasAnyWarning
              ? 'border-[var(--color-warning-border)] bg-[var(--color-warning-soft)]'
              : 'border-[var(--color-success-border)] bg-[var(--color-success-soft)]'
          }`}
        >
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <div className="flex items-center gap-2 flex-wrap">
              {hasAnyWarning ? (
                <AlertTriangle size={14} className="text-[var(--color-warning-text)] shrink-0" aria-hidden="true" />
              ) : (
                <CheckCircle2 size={14} className="text-[var(--color-success-text)] shrink-0" aria-hidden="true" />
              )}
              <span className="font-semibold text-[var(--color-brand)]">Import validation</span>
              <Badge tone="success">{bomPreviewData.matched.length} matched</Badge>
              {bomPreviewData.unmatched.length > 0 && (
                <Badge tone="warning">{bomPreviewData.unmatched.length} unmatched</Badge>
              )}
              {duplicateRows.length > 0 && (
                <Badge tone="warning">{duplicateRows.length} duplicate</Badge>
              )}
              {invalidRows.length > 0 && (
                <Badge tone="danger">{invalidRows.length} invalid</Badge>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {hasAnyWarning && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowPreviewDetails((v) => !v)}
                >
                  {showPreviewDetails ? 'Hide errors' : 'Show errors'}
                </Button>
              )}
              <Button
                variant="primary"
                size="sm"
                disabled={bomPreviewData.matched.length === 0}
                onClick={() => {
                  onUpdateSettings({
                    role_overrides: {
                      ...(result.settings.role_overrides ?? {}),
                      ...bomPreviewData.proposed_role_overrides,
                    },
                    part_metadata: {
                      ...(result.settings.part_metadata ?? {}),
                      ...Object.fromEntries(
                        Object.entries(bomPreviewData.proposed_part_metadata).map(([k, patch]) => [
                          k,
                          { ...(result.settings.part_metadata?.[k] ?? {}), ...patch },
                        ])
                      ),
                    },
                  });
                  setBomPreviewData(null);
                  onSetSaveMsg(`Applied ${pluralize(bomPreviewData.matched.length, 'part update')}`);
                }}
              >
                Apply {bomPreviewData.matched.length} valid
              </Button>
              <Button variant="secondary" size="sm" onClick={() => setBomPreviewData(null)}>
                Discard
              </Button>
            </div>
          </div>

          {showPreviewDetails && hasAnyWarning && (
            <div className="max-h-40 overflow-auto rounded-md border border-[var(--color-border)] bg-white">
              <table className="w-full text-left border-collapse text-[11px]">
                <thead className="bg-[var(--color-surface-subtle)] sticky top-0 text-[10px] uppercase text-[var(--color-text-subtle)]">
                  <tr>
                    <th className="px-2 py-1 border-b border-[var(--color-border)] w-12">Row</th>
                    <th className="px-2 py-1 border-b border-[var(--color-border)] w-28">Part No.</th>
                    <th className="px-2 py-1 border-b border-[var(--color-border)] w-20">Type</th>
                    <th className="px-2 py-1 border-b border-[var(--color-border)]">Issue</th>
                  </tr>
                </thead>
                <tbody>
                  {invalidRows.map((inv, idx) => (
                    <tr key={`inv-${idx}`} className="border-b border-[var(--color-border)]">
                      <td className="px-2 py-1 tabular-nums">{inv.row}</td>
                      <td className="px-2 py-1 font-medium text-[var(--color-brand)]">{inv.part_no}</td>
                      <td className="px-2 py-1"><Badge tone="danger">{inv.field}</Badge></td>
                      <td className="px-2 py-1 text-[var(--color-danger)]">{inv.reason}</td>
                    </tr>
                  ))}
                  {duplicateRows.map((dup, idx) => (
                    <tr key={`dup-${idx}`} className="border-b border-[var(--color-border)]">
                      <td className="px-2 py-1 tabular-nums">{dup.row}</td>
                      <td className="px-2 py-1 font-medium text-[var(--color-brand)]">{dup.part_no}</td>
                      <td className="px-2 py-1"><Badge tone="warning">duplicate</Badge></td>
                      <td className="px-2 py-1 text-[var(--color-warning-text)]">{dup.reason}</td>
                    </tr>
                  ))}
                  {bomPreviewData.unmatched.map((u, idx) => (
                    <tr key={`unm-${idx}`} className="border-b border-[var(--color-border)]">
                      <td className="px-2 py-1 tabular-nums">{u.row ?? '—'}</td>
                      <td className="px-2 py-1 font-medium text-[var(--color-brand)]">{u.part_no}</td>
                      <td className="px-2 py-1"><Badge tone="warning">unmatched</Badge></td>
                      <td className="px-2 py-1 text-[var(--color-warning-text)]">{u.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div className="flex-1 min-h-[280px] overflow-auto border border-[var(--color-border)] rounded-lg bg-[var(--color-surface)]">
        <table className="w-full text-left border-collapse text-[11px]">
          <thead className="bg-[var(--color-surface-subtle)] sticky top-0 z-10 text-[var(--color-text-muted)] uppercase tracking-wide text-[10px]">
            <tr>
              <th className="px-3 py-2.5 border-b border-[var(--color-border)] font-bold">Part No.</th>
              <th className="px-2 py-2.5 border-b border-[var(--color-border)] font-bold w-14 text-right">Qty</th>
              <th className="px-2 py-2.5 border-b border-[var(--color-border)] font-bold w-48">Role</th>
              <th className="px-2 py-2.5 border-b border-[var(--color-border)] font-bold">Material</th>
              <th className="px-2 py-2.5 border-b border-[var(--color-border)] font-bold">Finish</th>
              <th className="px-2 py-2.5 border-b border-[var(--color-border)] font-bold">Vendor</th>
              <th className="px-2.5 py-2.5 border-b border-[var(--color-border)] font-bold w-28">Source</th>
            </tr>
          </thead>
          <tbody>
            {filteredBom.length === 0 ? (
              <tr>
                <td colSpan={7} className="p-8 text-center text-[var(--color-text-subtle)]">
                  No matching parts.
                </td>
              </tr>
            ) : (
              filteredBom.map((b, idx) => {
                const pm: PartMeta = (result.settings.part_metadata ?? {})[b.part_no] ?? {};
                const currentRole = (result.settings.role_overrides ?? {})[b.part_no] ?? '';
                const detectedLabel = formatDetectedRole(detectedByPart[b.part_no]);
                const isEdited = Boolean(
                  currentRole || pm.material || pm.finish || pm.vendor || pm.make_or_buy
                );
                const setMeta = (patch: Partial<PartMeta>) =>
                  onUpdateSettings({
                    part_metadata: {
                      ...(result.settings.part_metadata ?? {}),
                      [b.part_no]: { ...pm, ...patch },
                    },
                  });
                return (
                  <tr
                    key={`${b.part_no}-${b.step_name}`}
                    className={`border-b border-[var(--color-border)] transition-colors hover:bg-[var(--color-accent-soft)]/50 ${
                      idx % 2 === 1 ? 'bg-[var(--color-surface-subtle)]/50' : ''
                    }`}
                  >
                    <td
                      className="px-3 py-1.5 font-semibold text-[var(--color-brand)] whitespace-nowrap"
                      title={b.step_name}
                    >
                      <span className="inline-flex items-center gap-1.5">
                        {isEdited && (
                          <span
                            className="w-1.5 h-1.5 rounded-full bg-[var(--color-accent)] shrink-0"
                            title="Edited"
                            aria-label="Edited"
                          />
                        )}
                        {b.part_no}
                      </span>
                    </td>
                    <td className="px-2 py-1.5 text-right tabular-nums">
                      <Badge>{b.qty}</Badge>
                    </td>
                    <td className="px-2 py-1.5">
                      <Select
                        selectSize="sm"
                        value={currentRole}
                        onChange={(e) => {
                          const val = e.target.value;
                          const nextRoles = { ...(result.settings.role_overrides ?? {}) };
                          if (!val) {
                            delete nextRoles[b.part_no];
                          } else {
                            nextRoles[b.part_no] = val as
                              | 'base'
                              | 'upright'
                              | 'deck'
                              | 'inner'
                              | 'panel'
                              | 'door'
                              | 'fastener';
                          }
                          onUpdateSettings({ role_overrides: nextRoles });
                        }}
                        aria-label={`Role for ${b.part_no}`}
                        className="w-full"
                      >
                        <option value="">{detectedLabel ? `Auto (${detectedLabel})` : 'Auto'}</option>
                        <option value="base">Base</option>
                        <option value="upright">Frame / Upright</option>
                        <option value="deck">Shelf / Deck</option>
                        <option value="inner">Inner part</option>
                        <option value="panel">Panel / Cover</option>
                        <option value="door">Door / Lid</option>
                        <option value="fastener">Fastener</option>
                      </Select>
                    </td>
                    <td className="px-2 py-1.5">
                      <Input
                        value={pm.material ?? ''}
                        onChange={(e) => setMeta({ material: e.target.value || null })}
                        aria-label={`Material for ${b.part_no}`}
                        className="min-h-7 py-0 text-[11px]"
                        placeholder={
                          extractedByPart[b.part_no]?.material
                            ? `File: ${extractedByPart[b.part_no].material}`
                            : ''
                        }
                      />
                    </td>
                    <td className="px-2 py-1.5">
                      <Input
                        value={pm.finish ?? ''}
                        onChange={(e) => setMeta({ finish: e.target.value || null })}
                        aria-label={`Finish for ${b.part_no}`}
                        className="min-h-7 py-0 text-[11px]"
                      />
                    </td>
                    <td className="px-2 py-1.5">
                      <Input
                        value={pm.vendor ?? ''}
                        onChange={(e) => setMeta({ vendor: e.target.value || null })}
                        aria-label={`Vendor for ${b.part_no}`}
                        className="min-h-7 py-0 text-[11px]"
                      />
                    </td>
                    <td className="px-2.5 py-1.5">
                      <Select
                        selectSize="sm"
                        aria-label={`Source for ${b.part_no}`}
                        value={pm.make_or_buy ?? ''}
                        onChange={(e) => setMeta({ make_or_buy: e.target.value as '' | 'make' | 'buy' })}
                        className="w-full"
                      >
                        <option value="">Not set</option>
                        <option value="make">Make</option>
                        <option value="buy">Buy</option>
                      </Select>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </ModalShell>
  );
};
