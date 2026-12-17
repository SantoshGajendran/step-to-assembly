import React, { useMemo, useState } from 'react';
import { previewBomImportFile } from '../api';
import type { AssemblyNode, ExtractedMetadata, ImportResult, PartMeta } from '../types';
import { ModalShell } from './ui/ModalShell';

export interface BomPreviewData {
  matched: Array<{ csv_part_no: string; matched_part_no: string; role?: string | null }>;
  unmatched: Array<{ part_no: string; reason: string }>;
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

  const handleClose = () => {
    setBomPreviewData(null);
    onClose();
  };

  return (
    <ModalShell
      title="BOM Enrichment & Part Roles"
      onClose={handleClose}
      closeLabel="Close BOM metadata modal"
      maxWidthClass="max-w-2xl"
      bodyClassName="p-4 flex-1 overflow-y-auto text-xs space-y-3"
      headerActions={
        <label className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[11px] font-semibold text-[#0B2A4A] cursor-pointer">
          Import CSV/XLSX
          <input
            type="file"
            accept=".csv,.tsv,.xlsx"
            className="hidden"
            onChange={async (e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (!f) return;
              setImportError(null);
              try {
                const preview = await previewBomImportFile(result.file_hash, f);
                setBomPreviewData(preview as unknown as BomPreviewData);
              } catch (err) {
                setImportError(err instanceof Error ? err.message : 'Failed to parse BOM file.');
              }
            }}
          />
        </label>
      }
      footer={
        <button
          type="button"
          onClick={async () => {
            if (dirty) await onSaveProject();
            handleClose();
          }}
          className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold text-xs"
        >
          Save &amp; Close
        </button>
      }
    >
      {importError && (
        <div className="p-2 rounded border border-red-200 bg-red-50 text-red-800 text-[11px]">
          {importError}
        </div>
      )}

        {bomPreviewData && (
          <div className="p-2 rounded border border-blue-200 bg-blue-50/70 space-y-1.5 text-[11px]">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-[#0B2A4A]">
                BOM Preview: {bomPreviewData.matched.length} matched, {bomPreviewData.unmatched.length} unmatched
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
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
                    onSetSaveMsg(`Applied ${bomPreviewData.matched.length} confirmed BOM updates`);
                  }}
                  className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
                >
                  Apply Confirmed
                </button>
                <button
                  type="button"
                  onClick={() => setBomPreviewData(null)}
                  className="px-2 py-0.5 rounded border border-slate-300 bg-white text-slate-700"
                >
                  Discard
                </button>
              </div>
            </div>
          </div>
        )}

        <div className="flex-1 overflow-auto border border-slate-200 rounded">
          <table className="w-full text-left border-collapse text-[11px]">
            <thead className="bg-slate-100 sticky top-0 text-[#0B2A4A]">
              <tr>
                <th className="p-1.5 border-b">Part No.</th>
                <th className="p-1.5 border-b">Role</th>
                <th className="p-1.5 border-b">Material</th>
                <th className="p-1.5 border-b">Finish</th>
                <th className="p-1.5 border-b">Vendor</th>
                <th className="p-1.5 border-b">Source</th>
              </tr>
            </thead>
            <tbody>
              {result.top_level_bom.map((b) => {
                const pm: PartMeta = (result.settings.part_metadata ?? {})[b.part_no] ?? {};
                const currentRole = (result.settings.role_overrides ?? {})[b.part_no] ?? '';
                const setMeta = (patch: Partial<PartMeta>) =>
                  onUpdateSettings({
                    part_metadata: {
                      ...(result.settings.part_metadata ?? {}),
                      [b.part_no]: { ...pm, ...patch },
                    },
                  });
                return (
                  <tr key={`${b.part_no}-${b.step_name}`} className="border-b border-slate-100">
                    <td className="p-1.5 font-semibold text-[#0B2A4A]">{b.part_no}</td>
                    <td className="p-1">
                      <select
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
                        className="px-1 py-0.5 border border-slate-200 rounded bg-white"
                      >
                        <option value="">(Auto)</option>
                        <option value="base">Base</option>
                        <option value="upright">Upright / Frame</option>
                        <option value="deck">Deck / Shelf</option>
                        <option value="inner">Inner / Core</option>
                        <option value="panel">Panel / Cover</option>
                        <option value="door">Door / Closure</option>
                        <option value="fastener">Fastener</option>
                      </select>
                    </td>
                    <td className="p-1">
                      <input
                        type="text"
                        value={pm.material ?? ''}
                        onChange={(e) => setMeta({ material: e.target.value || null })}
                        className="w-full px-1.5 py-0.5 border border-slate-200 rounded"
                        placeholder={
                          extractedByPart[b.part_no]?.material
                            ? `STEP: ${extractedByPart[b.part_no].material}`
                            : 'e.g. 304 SS'
                        }
                        title={
                          extractedByPart[b.part_no]?.material
                            ? `Extracted from STEP XCAF: ${extractedByPart[b.part_no].material}`
                            : undefined
                        }
                      />
                    </td>
                    <td className="p-1">
                      <input
                        type="text"
                        value={pm.finish ?? ''}
                        onChange={(e) => setMeta({ finish: e.target.value || null })}
                        className="w-full px-1.5 py-0.5 border border-slate-200 rounded"
                        placeholder="e.g. Powder"
                      />
                    </td>
                    <td className="p-1">
                      <input
                        type="text"
                        value={pm.vendor ?? ''}
                        onChange={(e) => setMeta({ vendor: e.target.value || null })}
                        className="w-full px-1.5 py-0.5 border border-slate-200 rounded"
                        placeholder="McMaster"
                      />
                    </td>
                    <td className="p-1">
                      <select
                        value={pm.make_or_buy ?? ''}
                        onChange={(e) => setMeta({ make_or_buy: e.target.value as '' | 'make' | 'buy' })}
                        className="px-1 py-0.5 border border-slate-200 rounded"
                      >
                        <option value="">-</option>
                        <option value="make">Make</option>
                        <option value="buy">Buy</option>
                      </select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
    </ModalShell>
  );
};
