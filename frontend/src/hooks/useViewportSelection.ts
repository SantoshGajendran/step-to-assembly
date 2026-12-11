import { useCallback, useState } from 'react';
import type { SelectionLevel } from '../components/RecordSequencePanel';
import type { AssemblyNode } from '../types';

export function useViewportSelection(
  nodeById: Map<string, AssemblyNode>,
  gatherLeaves: (node: AssemblyNode) => AssemblyNode[]
) {
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [locateUnitId, setLocateUnitId] = useState<string | null>(null);
  const [locatedLeafIds, setLocatedLeafIds] = useState<Set<string>>(new Set());
  const [locateStepIdx, setLocateStepIdx] = useState<number | null>(null);
  const [locateStepTitle, setLocateStepTitle] = useState<string | null>(null);
  const [locateSource, setLocateSource] = useState<'3d' | 'card' | 'search' | null>(null);
  const [selectionLevel, setSelectionLevel] = useState<SelectionLevel>('part');
  const [matchIdenticalByGeometry, setMatchIdenticalByGeometry] = useState(true);
  const [showGhosts, setShowGhosts] = useState(true);
  const [xrayMode, setXrayMode] = useState(false);
  const [hiddenLeafIds, setHiddenLeafIds] = useState<Set<string>>(new Set());
  const [isolatedLeafIds, setIsolatedLeafIds] = useState<Set<string> | null>(null);
  const [justAddedUnitIds, setJustAddedUnitIds] = useState<Set<string>>(new Set());
  const [highlightedLeafIds, setHighlightedLeafIds] = useState<Set<string>>(new Set());
  const [selectedSeqUnitId, setSelectedSeqUnitId] = useState<string | null>(null);
  const [fitSelectedSeq, setFitSelectedSeq] = useState(0);

  const clearViewportSelection = useCallback(() => {
    setSelectedId(null);
    setHoveredId(null);
    setLocateUnitId(null);
    setLocatedLeafIds(new Set());
    setLocateStepIdx(null);
    setLocateStepTitle(null);
    setLocateSource(null);
    setHighlightedLeafIds(new Set());
    setHiddenLeafIds(new Set());
    setIsolatedLeafIds(null);
    setJustAddedUnitIds(new Set());
    setSelectedSeqUnitId(null);
  }, []);

  const highlightNodeIn3D = useCallback(
    (node: AssemblyNode) => {
      const lids = gatherLeaves(node).map((l) => l.id);
      setHighlightedLeafIds(new Set(lids));
      setSelectedId(lids[0] ?? null);
    },
    [gatherLeaves]
  );

  const triggerFitSelected = useCallback(() => {
    setFitSelectedSeq((s) => s + 1);
  }, []);

  const hideUnitLeaves = useCallback(
    (unitId: string | null) => {
      if (!unitId) return;
      const nd = nodeById.get(unitId);
      const lids = nd ? gatherLeaves(nd).map((l) => l.id) : [unitId];
      setHiddenLeafIds((prev) => new Set([...prev, ...lids]));
    },
    [nodeById, gatherLeaves]
  );

  const isolateUnitLeaves = useCallback(
    (unitId: string | null) => {
      if (!unitId) return;
      const nd = nodeById.get(unitId);
      const lids = nd ? gatherLeaves(nd).map((l) => l.id) : [unitId];
      setIsolatedLeafIds(new Set(lids));
    },
    [nodeById, gatherLeaves]
  );

  const unhideAllLeaves = useCallback(() => {
    setHiddenLeafIds(new Set());
    setIsolatedLeafIds(null);
  }, []);

  return {
    hoveredId,
    setHoveredId,
    selectedId,
    setSelectedId,
    locateUnitId,
    setLocateUnitId,
    locatedLeafIds,
    setLocatedLeafIds,
    locateStepIdx,
    setLocateStepIdx,
    locateStepTitle,
    setLocateStepTitle,
    locateSource,
    setLocateSource,
    selectionLevel,
    setSelectionLevel,
    matchIdenticalByGeometry,
    setMatchIdenticalByGeometry,
    showGhosts,
    setShowGhosts,
    xrayMode,
    setXrayMode,
    hiddenLeafIds,
    setHiddenLeafIds,
    isolatedLeafIds,
    setIsolatedLeafIds,
    justAddedUnitIds,
    setJustAddedUnitIds,
    highlightedLeafIds,
    setHighlightedLeafIds,
    selectedSeqUnitId,
    setSelectedSeqUnitId,
    fitSelectedSeq,
    setFitSelectedSeq,
    clearViewportSelection,
    highlightNodeIn3D,
    triggerFitSelected,
    hideUnitLeaves,
    isolateUnitLeaves,
    unhideAllLeaves,
  };
}
