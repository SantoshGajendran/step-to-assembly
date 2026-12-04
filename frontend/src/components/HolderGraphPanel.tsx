import React, { useMemo, useState } from 'react';
import { CheckCircle2, Layers, XCircle } from 'lucide-react';

export interface HolderNodeInfo {
  index: number;
  unit_id: string;
  part_no: string;
  step_name: string;
  role: string;
  is_base: boolean;
  elevation_min: number;
  elevation_max: number;
  under_supports: number[];
  side_holders: number[];
  holders: number[];
  fastening_neighbours: number[];
  needs_holders: boolean;
  required_holders: number;
  grounded: boolean;
}

export interface HolderGraphData {
  up_axis_idx: number;
  up_sign: number;
  base_indices: number[];
  base_band_max: number;
  cycles: number[][];
  nodes: HolderNodeInfo[];
}

export const HolderGraphPanel: React.FC<{
  graph: HolderGraphData | null;
  selectedUnitId: string | null;
  onSelectUnit: (unitId: string, holderUnitIds: string[]) => void;
}> = ({ graph, selectedUnitId, onSelectUnit }) => {
  const [filterText, setFilterText] = useState('');

  const nodeByIdx = useMemo(() => {
    const m = new Map<number, HolderNodeInfo>();
    if (graph) {
      for (const n of graph.nodes) m.set(n.index, n);
    }
    return m;
  }, [graph]);

  const selectedNode = useMemo(
    () => graph?.nodes.find((n) => n.unit_id === selectedUnitId) ?? null,
    [graph, selectedUnitId]
  );

  const filtered = useMemo(() => {
    if (!graph) return [];
    const q = filterText.trim().toLowerCase();
    if (!q) return graph.nodes;
    return graph.nodes.filter(
      (n) =>
        n.part_no.toLowerCase().includes(q) ||
        n.step_name.toLowerCase().includes(q) ||
        n.role.toLowerCase().includes(q)
    );
  }, [graph, filterText]);

  if (!graph) {
    return (
      <div className="p-3 text-xs text-slate-500">Loading holder graph...</div>
    );
  }

  const axisName = `${graph.up_sign > 0 ? '+' : '-'}${['X', 'Y', 'Z'][graph.up_axis_idx]}`;
  const groundedCount = graph.nodes.filter((n) => n.grounded).length;

  return (
    <div data-testid="holder-graph-panel" className="flex flex-col h-full text-xs">
      <div className="p-2.5 border-b border-slate-200 bg-slate-50 space-y-1.5">
        <div className="flex items-center justify-between font-bold text-[#0B2A4A]">
          <span className="flex items-center gap-1">
            <Layers size={13} /> Holder Graph
          </span>
          <span className="text-[10px] px-1.5 py-0.5 rounded bg-white border border-slate-300">
            Up: {axisName} • {groundedCount}/{graph.nodes.length} grounded
          </span>
        </div>
        {graph.cycles.length > 0 && (
          <div className="text-[10px] text-amber-800 bg-amber-50 border border-amber-200 rounded px-2 py-0.5">
            {graph.cycles.length} closed holder cycle(s) detected
          </div>
        )}
        <input
          type="text"
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
          placeholder="Filter parts or roles..."
          className="w-full px-2 py-1 text-[11px] border border-slate-300 rounded bg-white"
        />
      </div>

      {selectedNode && (
        <div className="p-2.5 bg-emerald-50/70 border-b border-emerald-200 space-y-1">
          <div className="flex items-center justify-between">
            <span className="font-bold text-[#0B2A4A]">{selectedNode.part_no}</span>
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-white border border-slate-300">
              {selectedNode.role} • min {selectedNode.required_holders} holder(s)
            </span>
          </div>
          <div className="text-[11px] text-slate-700">
            <strong>Under-supports ({selectedNode.under_supports.length}):</strong>{' '}
            {selectedNode.under_supports.map((i) => nodeByIdx.get(i)?.part_no).join(', ') || 'None'}
          </div>
          <div className="text-[11px] text-slate-700">
            <strong>Side-holders ({selectedNode.side_holders.length}):</strong>{' '}
            {selectedNode.side_holders.map((i) => nodeByIdx.get(i)?.part_no).join(', ') || 'None'}
          </div>
          <div className="text-[11px] text-slate-600">
            <strong>Fastening neighbours:</strong>{' '}
            {selectedNode.fastening_neighbours.map((i) => nodeByIdx.get(i)?.part_no).join(', ') || 'None'}
          </div>
        </div>
      )}

      <div className="flex-1 overflow-auto">
        <table className="w-full text-[11px] border-collapse">
          <thead className="bg-slate-100 sticky top-0 text-left text-[10px] uppercase text-slate-600">
            <tr>
              <th className="p-1.5 border-b">Part</th>
              <th className="p-1.5 border-b">Holders</th>
              <th className="p-1.5 border-b text-center">Grounded</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((n) => {
              const isSel = n.unit_id === selectedUnitId;
              const hNames = n.holders.map((i) => nodeByIdx.get(i)?.part_no).filter(Boolean);
              return (
                <tr
                  key={n.unit_id}
                  data-holder-part={n.part_no}
                  onClick={() => {
                    const hIds = n.holders
                      .map((i) => nodeByIdx.get(i)?.unit_id)
                      .filter((x): x is string => !!x);
                    onSelectUnit(n.unit_id, hIds);
                  }}
                  className={`cursor-pointer border-b border-slate-100 hover:bg-blue-50/60 ${
                    isSel ? 'bg-blue-100/80 font-semibold' : ''
                  }`}
                >
                  <td className="p-1.5">
                    <div className="text-[#0B2A4A] truncate max-w-[110px]">{n.part_no}</div>
                    <div className="text-[9px] text-slate-500">{n.role}</div>
                  </td>
                  <td className="p-1.5 text-slate-700 truncate max-w-[120px]" title={hNames.join(', ')}>
                    {hNames.length > 0 ? `${hNames.length}: ${hNames.slice(0, 2).join(', ')}` : '—'}
                  </td>
                  <td className="p-1.5 text-center">
                    {n.grounded ? (
                      <CheckCircle2 size={13} className="inline text-emerald-600" />
                    ) : (
                      <XCircle size={13} className="inline text-red-500" />
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};
