import type { AssemblyNode, AssemblyStep } from '../types';

export type SortMode = 'part_no' | 'name_az' | 'seq_order' | 'qty' | 'volume' | 'height';
export type StatusFilter = 'all' | 'sequenced' | 'unsequenced' | 'next_unsequenced';
export type SizeFilter = 'all' | 'small' | 'medium' | 'large';

export interface SequencePlacement {
  seqPos: number;      // 1-based global position across all recorded steps
  stepNumber: number;  // 1-based step number
  stepIdx: number;     // 0-based step index
  partIdxInStep: number;
}

export interface ComponentEntry {
  id: string;
  unitId: string; // top-level sequenceable unit id in tree.children
  isTopUnit: boolean;
  partNo: string;
  stepName: string;
  instanceName: string;
  instancePath: string;
  nodeType: 'subassembly' | 'part';
  subassemblyId: string | null;
  subassemblyName: string;
  role: string;
  volumeMm3: number;
  minY: number;
  maxY: number;
  dimsMm: [number, number, number];
  center: [number, number, number];
  meshId: string | null;
  leafIds: string[];
  identicalCount: number;
  seqPos: number | null;
  stepNumber: number | null;
  stepIdx: number | null;
  // Pre-normalized strings for fast <100ms search across 5,000+ parts
  normPartNo: string;
  normStepName: string;
  normInstanceName: string;
  normSubName: string;
}

export interface ComponentIndex {
  entries: ComponentEntry[];
  topEntries: ComponentEntry[];
  byId: Map<string, ComponentEntry>;
  byLeafId: Map<string, ComponentEntry>;
  subassemblies: Array<{ id: string; name: string; count: number }>;
  roles: string[];
}

export interface ParsedSearchQuery {
  freeTerms: string[];
  pnTerms: string[];
  nameTerms: string[];
  subTerms: string[];
  roleTerms: string[];
  stepNumbers: number[];
  seqRanges: Array<{ min: number; max: number }>;
  highlightTerms: string[];
}

export interface ComponentFilterOptions {
  query: string;
  status: StatusFilter;
  subassemblyId: string; // 'all' or specific subassembly id
  role: string;          // 'all' or specific role
  size: SizeFilter;
  sortBy: SortMode;
  includeSubChildren?: boolean;
}

export interface IdenticalGroup {
  key: string;
  partNo: string;
  stepName: string;
  role: string;
  qty: number;
  entries: ComponentEntry[];
  sequencedCount: number;
  minSeqPos: number | null;
  totalVolume: number;
  minY: number;
}

export function normalizeSearchText(s: string): string {
  return (s || '').toLowerCase().replace(/[-_\s]+/g, '');
}

function inferDynamicRole(node: AssemblyNode): string {
  if (node.role) return node.role;
  const pn = (node.part_no || node.step_name || '').toUpperCase();
  const sn = (node.step_name || '').toUpperCase();
  if (pn.startsWith('FR') || sn.includes('FRAME')) return 'frame';
  if (sn.includes('BASE')) return 'base';
  if (node.node_type === 'subassembly' && sn.includes('DOOR')) return 'door';
  if (sn.includes('HINGE') || sn.includes('LATCH')) return 'hardware';
  if (pn.startsWith('RL') || pn.startsWith('ARL')) return 'rail';
  if (pn.startsWith('BF') || pn.startsWith('BX') || pn.startsWith('CP') || pn.startsWith('ACP')) return 'internal';
  if (pn.startsWith('PN') || pn.startsWith('PL') || pn.startsWith('CV')) return 'panel';
  if (node.bbox) {
    const dx = Math.max(0.1, node.bbox.max[0] - node.bbox.min[0]);
    const dy = Math.max(0.1, node.bbox.max[1] - node.bbox.min[1]);
    const dz = Math.max(0.1, node.bbox.max[2] - node.bbox.min[2]);
    const dims = [dx, dy, dz].sort((a, b) => a - b);
    if (dims[0] < 12 && dims[2] / dims[0] > 15 && dims[1] / dims[0] > 6) return 'panel';
    if (dims[2] / Math.max(0.1, dims[1]) > 6 && dims[1] < 120) return 'rail';
    if (dims[2] < 80 && node.volume_mm3 < 25000) return 'hardware';
  }
  return node.node_type === 'subassembly' ? 'subassembly' : 'general';
}

function gatherLeaves(node: AssemblyNode, out: string[] = []): string[] {
  if (node.node_type === 'part') {
    out.push(node.id);
  }
  for (const c of node.children) gatherLeaves(c, out);
  return out;
}

function firstMeshId(node: AssemblyNode): string | null {
  if (node.mesh_id) return node.mesh_id;
  for (const c of node.children) {
    const m = firstMeshId(c);
    if (m) return m;
  }
  return null;
}

export function buildSequencePlacementMap(recordedSteps: AssemblyStep[]): Map<string, SequencePlacement> {
  const map = new Map<string, SequencePlacement>();
  let globalPos = 0;
  recordedSteps.forEach((st, stepIdx) => {
    st.parts.forEach((sp, partIdxInStep) => {
      globalPos += 1;
      if (!map.has(sp.unit_id)) {
        map.set(sp.unit_id, {
          seqPos: globalPos,
          stepNumber: st.step_number,
          stepIdx,
          partIdxInStep,
        });
      }
    });
  });
  return map;
}

export function buildComponentIndex(
  tree: AssemblyNode | null,
  recordedSteps: AssemblyStep[]
): ComponentIndex {
  const entries: ComponentEntry[] = [];
  const topEntries: ComponentEntry[] = [];
  const byId = new Map<string, ComponentEntry>();
  const byLeafId = new Map<string, ComponentEntry>();
  const subMap = new Map<string, { id: string; name: string; count: number }>();
  const roleSet = new Set<string>();

  if (!tree) {
    return { entries, topEntries, byId, byLeafId, subassemblies: [], roles: [] };
  }

  const seqMap = buildSequencePlacementMap(recordedSteps);

  // Count identical top-level units by partNo
  const pnCounts = new Map<string, number>();
  for (const u of tree.children) {
    const pn = u.part_no || u.step_name || u.id;
    pnCounts.set(pn, (pnCounts.get(pn) ?? 0) + 1);
  }

  const makeEntry = (
    node: AssemblyNode,
    topUnitId: string,
    isTopUnit: boolean,
    subId: string | null,
    subName: string
  ): ComponentEntry => {
    const partNo = node.part_no || node.step_name || node.id;
    const stepName = node.step_name || partNo;
    const instanceName = node.instance_name || stepName;
    const leafIds = gatherLeaves(node, []);
    const minY = node.bbox ? node.bbox.min[1] : 0;
    const maxY = node.bbox ? node.bbox.max[1] : 0;
    const dimsMm: [number, number, number] = node.bbox
      ? [
          Math.max(0, node.bbox.max[0] - node.bbox.min[0]),
          Math.max(0, node.bbox.max[1] - node.bbox.min[1]),
          Math.max(0, node.bbox.max[2] - node.bbox.min[2]),
        ]
      : [0, 0, 0];
    const center: [number, number, number] = node.bbox
      ? [
          0.5 * (node.bbox.min[0] + node.bbox.max[0]),
          0.5 * (node.bbox.min[1] + node.bbox.max[1]),
          0.5 * (node.bbox.min[2] + node.bbox.max[2]),
        ]
      : [0, 0, 0];
    const role = inferDynamicRole(node);
    roleSet.add(role);
    const placement = seqMap.get(topUnitId);

    return {
      id: node.id,
      unitId: topUnitId,
      isTopUnit,
      partNo,
      stepName,
      instanceName,
      instancePath: node.instance_path ?? '',
      nodeType: node.node_type === 'subassembly' ? 'subassembly' : 'part',
      subassemblyId: subId,
      subassemblyName: subName,
      role,
      volumeMm3: node.volume_mm3 || 0,
      minY,
      maxY,
      dimsMm,
      center,
      meshId: firstMeshId(node),
      leafIds,
      identicalCount: isTopUnit ? pnCounts.get(partNo) ?? 1 : 1,
      seqPos: placement ? placement.seqPos : null,
      stepNumber: placement ? placement.stepNumber : null,
      stepIdx: placement ? placement.stepIdx : null,
      normPartNo: normalizeSearchText(partNo),
      normStepName: normalizeSearchText(stepName),
      normInstanceName: normalizeSearchText(instanceName),
      normSubName: normalizeSearchText(subName),
    };
  };

  for (const u of tree.children) {
    const isSub = u.node_type === 'subassembly' && u.children.length > 0;
    const subName = isSub ? u.part_no || u.step_name : 'Top-level parts';
    const subId = isSub ? u.id : '__top__';

    const topEntry = makeEntry(u, u.id, true, subId, subName);
    entries.push(topEntry);
    topEntries.push(topEntry);
    byId.set(topEntry.id, topEntry);
    for (const lid of topEntry.leafIds) {
      if (!byLeafId.has(lid)) byLeafId.set(lid, topEntry);
    }

    const existingSub = subMap.get(subId);
    if (existingSub) {
      existingSub.count += 1;
    } else {
      subMap.set(subId, { id: subId, name: subName, count: 1 });
    }

    if (isSub) {
      const walkSubChildren = (parent: AssemblyNode) => {
        for (const ch of parent.children) {
          const chEntry = makeEntry(ch, u.id, false, u.id, subName);
          entries.push(chEntry);
          byId.set(chEntry.id, chEntry);
          if (ch.node_type === 'part') {
            byLeafId.set(ch.id, chEntry);
          }
          if (ch.children.length > 0) walkSubChildren(ch);
        }
      };
      walkSubChildren(u);
    }
  }

  return {
    entries,
    topEntries,
    byId,
    byLeafId,
    subassemblies: Array.from(subMap.values()),
    roles: Array.from(roleSet).sort(),
  };
}

export function parseSearchQuery(raw: string): ParsedSearchQuery {
  const parsed: ParsedSearchQuery = {
    freeTerms: [],
    pnTerms: [],
    nameTerms: [],
    subTerms: [],
    roleTerms: [],
    stepNumbers: [],
    seqRanges: [],
    highlightTerms: [],
  };

  const tokens = (raw || '').trim().split(/\s+/).filter(Boolean);
  for (const tok of tokens) {
    const colonIdx = tok.indexOf(':');
    if (colonIdx > 0) {
      const key = tok.slice(0, colonIdx).toLowerCase();
      const val = tok.slice(colonIdx + 1);
      if (!val) continue;
      if (key === 'pn' || key === 'part') {
        parsed.pnTerms.push(val);
        parsed.highlightTerms.push(val.replace(/\*/g, ''));
        continue;
      }
      if (key === 'name') {
        parsed.nameTerms.push(val);
        parsed.highlightTerms.push(val.replace(/\*/g, ''));
        continue;
      }
      if (key === 'sub') {
        parsed.subTerms.push(val);
        parsed.highlightTerms.push(val.replace(/\*/g, ''));
        continue;
      }
      if (key === 'role') {
        parsed.roleTerms.push(val.toLowerCase());
        continue;
      }
      if (key === 'step') {
        const n = parseInt(val, 10);
        if (!Number.isNaN(n)) parsed.stepNumbers.push(n);
        continue;
      }
      if (key === 'seq') {
        const rangeMatch = val.match(/^(\d+)-(\d+)$/);
        if (rangeMatch) {
          const a = parseInt(rangeMatch[1], 10);
          const b = parseInt(rangeMatch[2], 10);
          parsed.seqRanges.push({ min: Math.min(a, b), max: Math.max(a, b) });
        } else {
          const single = parseInt(val, 10);
          if (!Number.isNaN(single)) parsed.seqRanges.push({ min: single, max: single });
        }
        continue;
      }
    }
    parsed.freeTerms.push(tok);
    const cleanHl = tok.replace(/\*/g, '');
    if (cleanHl) parsed.highlightTerms.push(cleanHl);
  }
  return parsed;
}

const wildcardCache = new Map<string, { raw: RegExp; norm: RegExp }>();

function getWildcardRegex(term: string): { raw: RegExp; norm: RegExp } {
  let cached = wildcardCache.get(term);
  if (!cached) {
    const escaped = term
      .toLowerCase()
      .split('*')
      .map((seg) => seg.replace(/[.+?^${}()|[\]\\]/g, '\\$&'))
      .join('.*');
    const normTerm = term
      .toLowerCase()
      .split('*')
      .map((seg) => seg.replace(/[-_\s]+/g, '').replace(/[.+?^${}()|[\]\\]/g, '\\$&'))
      .join('.*');
    cached = { raw: new RegExp(escaped, 'i'), norm: new RegExp(normTerm, 'i') };
    if (wildcardCache.size > 200) wildcardCache.clear();
    wildcardCache.set(term, cached);
  }
  return cached;
}

function matchWildcardOrNorm(rawTarget: string, normTarget: string, term: string): boolean {
  if (term.includes('*')) {
    const { raw, norm } = getWildcardRegex(term);
    if (raw.test(rawTarget)) return true;
    return norm.test(normTarget);
  }
  const low = term.toLowerCase();
  if (rawTarget.toLowerCase().includes(low)) return true;
  const norm = normalizeSearchText(term);
  return norm.length > 0 && normTarget.includes(norm);
}

export function matchesParsedQuery(entry: ComponentEntry, q: ParsedSearchQuery): boolean {
  for (const t of q.pnTerms) {
    if (!matchWildcardOrNorm(entry.partNo, entry.normPartNo, t)) return false;
  }
  for (const t of q.nameTerms) {
    const hit =
      matchWildcardOrNorm(entry.stepName, entry.normStepName, t) ||
      matchWildcardOrNorm(entry.instanceName, entry.normInstanceName, t);
    if (!hit) return false;
  }
  for (const t of q.subTerms) {
    if (!matchWildcardOrNorm(entry.subassemblyName, entry.normSubName, t)) return false;
  }
  for (const r of q.roleTerms) {
    if (!entry.role.toLowerCase().includes(r)) return false;
  }
  if (q.stepNumbers.length > 0) {
    if (entry.stepNumber === null || !q.stepNumbers.includes(entry.stepNumber)) return false;
  }
  if (q.seqRanges.length > 0) {
    if (entry.seqPos === null) return false;
    const inAny = q.seqRanges.some((r) => entry.seqPos! >= r.min && entry.seqPos! <= r.max);
    if (!inAny) return false;
  }
  for (const t of q.freeTerms) {
    const hit =
      matchWildcardOrNorm(entry.partNo, entry.normPartNo, t) ||
      matchWildcardOrNorm(entry.stepName, entry.normStepName, t) ||
      matchWildcardOrNorm(entry.instanceName, entry.normInstanceName, t) ||
      matchWildcardOrNorm(entry.subassemblyName, entry.normSubName, t);
    if (!hit) return false;
  }
  return true;
}

export function filterAndSortComponents(
  index: ComponentIndex,
  opts: ComponentFilterOptions
): ComponentEntry[] {
  const pool = opts.includeSubChildren ? index.entries : index.topEntries;
  const q = parseSearchQuery(opts.query);

  let filtered = pool.filter((e) => {
    if (opts.status === 'sequenced' && e.seqPos === null) return false;
    if ((opts.status === 'unsequenced' || opts.status === 'next_unsequenced') && e.seqPos !== null) {
      return false;
    }
    if (opts.subassemblyId !== 'all' && e.subassemblyId !== opts.subassemblyId) return false;
    if (opts.role !== 'all' && e.role !== opts.role) return false;
    if (opts.size === 'small' && e.volumeMm3 >= 50000) return false;
    if (opts.size === 'medium' && (e.volumeMm3 < 50000 || e.volumeMm3 > 1000000)) return false;
    if (opts.size === 'large' && e.volumeMm3 <= 1000000) return false;
    return matchesParsedQuery(e, q);
  });

  const sortMode = opts.status === 'next_unsequenced' ? 'height' : opts.sortBy;
  filtered = [...filtered].sort((a, b) => {
    switch (sortMode) {
      case 'name_az':
        return a.stepName.localeCompare(b.stepName) || a.partNo.localeCompare(b.partNo);
      case 'part_no':
        return a.partNo.localeCompare(b.partNo) || a.minY - b.minY;
      case 'seq_order': {
        const sa = a.seqPos ?? Number.MAX_SAFE_INTEGER;
        const sb = b.seqPos ?? Number.MAX_SAFE_INTEGER;
        return sa - sb || a.partNo.localeCompare(b.partNo);
      }
      case 'qty':
        return b.identicalCount - a.identicalCount || a.partNo.localeCompare(b.partNo);
      case 'volume':
        return b.volumeMm3 - a.volumeMm3 || a.partNo.localeCompare(b.partNo);
      case 'height':
        return a.minY - b.minY || b.volumeMm3 - a.volumeMm3;
      default:
        return 0;
    }
  });

  return filtered;
}

export function groupIdenticalEntries(entries: ComponentEntry[]): IdenticalGroup[] {
  const map = new Map<string, IdenticalGroup>();
  for (const e of entries) {
    const key = e.partNo;
    let grp = map.get(key);
    if (!grp) {
      grp = {
        key,
        partNo: e.partNo,
        stepName: e.stepName,
        role: e.role,
        qty: 0,
        entries: [],
        sequencedCount: 0,
        minSeqPos: null,
        totalVolume: 0,
        minY: e.minY,
      };
      map.set(key, grp);
    }
    grp.qty += 1;
    grp.entries.push(e);
    grp.totalVolume += e.volumeMm3;
    grp.minY = Math.min(grp.minY, e.minY);
    if (e.seqPos !== null) {
      grp.sequencedCount += 1;
      grp.minSeqPos = grp.minSeqPos === null ? e.seqPos : Math.min(grp.minSeqPos, e.seqPos);
    }
  }
  return Array.from(map.values());
}

export function findHighlightSegments(
  text: string,
  terms: string[]
): Array<{ text: string; match: boolean }> {
  if (!text || terms.length === 0) return [{ text, match: false }];
  const cleanTerms = terms
    .map((t) => t.trim())
    .filter((t) => t.length > 0)
    .map((t) => t.replace(/[.+?^${}()|[\]\\]/g, '\\$&'));
  if (cleanTerms.length === 0) return [{ text, match: false }];
  const rx = new RegExp(`(${cleanTerms.join('|')})`, 'ig');
  const parts = text.split(rx);
  return parts
    .filter((p) => p.length > 0)
    .map((p) => ({
      text: p,
      match: cleanTerms.some((ct) => new RegExp(`^${ct}$`, 'i').test(p)),
    }));
}
