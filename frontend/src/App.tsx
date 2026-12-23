import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Copy,
  Save,
  X,
} from 'lucide-react';
import { CadViewer, BuildPlaybackState, RecordViewState } from './components/CadViewer';
import { HudTopLeft, HudTopCenter } from './components/CanvasHUDContent';
import { ActiveStepInspector } from './components/StepEditorPanel';
import { ExportPdfModal } from './components/ExportPdfModal';
import { GlobalLoadingIndicator } from './components/GlobalLoadingIndicator';
import { SetupStagePanel, SetupPanelTab } from './components/SetupStagePanel';
import { SequenceStagePanel } from './components/SequenceStagePanel';
import { ReviewStagePanel } from './components/ReviewStagePanel';
import { ExportStagePanel } from './components/ExportStagePanel';
import { TimelineTransport } from './components/TimelineTransport';
import { HomeView } from './components/HomeView';
import { ProjectSettingsModal } from './components/ProjectSettingsModal';
import { BomMetaModal } from './components/BomMetaModal';
import { WorkbenchHeader } from './components/WorkbenchHeader';
import { DraftRecoveryBanner } from './components/DraftRecoveryBanner';
import { SimulationDrawer } from './components/SimulationDrawer';
import { ShortcutsModal } from './components/ShortcutsModal';
import type { GlobalLoadingTask } from './components/GlobalLoadingIndicator';
import { LiveSheetPreview } from './components/LiveSheetPreview';
import { RevisionDiffModal } from './components/RevisionDiffModal';
import { ConfirmActionModal } from './components/ConfirmActionModal';
import { CompareBuildsModal } from './components/CompareBuildsModal';
import type {
  AssemblyNode,
  AssemblyStep,
  BuildVariant,
  ExportReadinessReport,
  HealthInfo,
  ImportResult,
  JobStatus,
  PlaybackOverlays,
  ProjectDraft,
  ProjectSettings,
  SelectionLevel,
  SequenceDiagnosticIssue,
  SimulationPathSegment,
  StepCamera,
  StepPart,
  SubassemblySpec,
  UpAxisChoice,
} from './types';
import { downloadCanvasSnapshot } from './utils/canvasCapture';
import { loadUserPreferences, saveUserPreferences } from './utils/preferences';
import { createStepListOps } from './utils/stepOperations';
import { collectLeaves as gatherLeafNodes } from './utils/tree';
import { useAutoRecord } from './hooks/useAutoRecord';
import { useDraftAutosave } from './hooks/useDraftAutosave';
import { useKeyboardShortcuts } from './hooks/useKeyboardShortcuts';
import { useProjectLifecycle } from './hooks/useProjectLifecycle';
import { useSimulation } from './hooks/useSimulation';
import { GlobalUndoEntry, useVariantEditor } from './hooks/useVariantEditor';
import { useViewportSelection } from './hooks/useViewportSelection';
import { useWorkspaceLayout } from './hooks/useWorkspaceLayout';

type PanelSectionId = 'prepare' | 'steps' | 'checks' | 'export';

const WORKFLOW_STAGES: ReadonlyArray<{ id: PanelSectionId; num: number; shortLabel: string; fullTitle: string }> = [
  { id: 'prepare', num: 1, shortLabel: 'Prepare', fullTitle: 'Prepare Model' },
  { id: 'steps', num: 2, shortLabel: 'Steps', fullTitle: 'Assembly Steps' },
  { id: 'checks', num: 3, shortLabel: 'Verify', fullTitle: 'Check & Simulate' },
  { id: 'export', num: 4, shortLabel: 'Export', fullTitle: 'Preview & Export' },
];

export function App() {
  const [job, setJob] = useState<JobStatus | null>(null);
  const [exportJob, setExportJob] = useState<JobStatus | null>(null);
  const [meshLoading, setMeshLoading] = useState<{ loaded: number; total: number } | null>(null);
  const [sheetPreviewLoading, setSheetPreviewLoading] = useState<string | null>(null);
  const [revisionDiffLoading, setRevisionDiffLoading] = useState<string | null>(null);
  const [exportReadinessLoading, setExportReadinessLoading] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [partThumbnails, setPartThumbnails] = useState<Record<string, string>>({});
  const [tab, setTab] = useState<'steps' | 'tree' | 'mounting'>('steps');
  const [activePanelSection, setActivePanelSectionRaw] = useState<PanelSectionId>('prepare');
  const [stageSlideDir, setStageSlideDir] = useState<'forward' | 'backward'>('forward');
  const setActivePanelSection = (next: PanelSectionId) => {
    const curIdx = WORKFLOW_STAGES.findIndex((s) => s.id === activePanelSection);
    const nextIdx = WORKFLOW_STAGES.findIndex((s) => s.id === next);
    if (nextIdx !== curIdx) {
      setStageSlideDir(nextIdx > curIdx ? 'forward' : 'backward');
    }
    setActivePanelSectionRaw(next);
  };
  const [exportInitialMode, setExportInitialMode] = useState<'static' | '3d'>('static');
  const [stageExportReadiness, setStageExportReadiness] = useState<ExportReadinessReport | null>(null);
  const [stageExportReadinessError, setStageExportReadinessError] = useState<string | null>(null);
  const [stageExportReadinessLoading, setStageExportReadinessLoading] = useState(false);
  const [stageExportReadinessRetryKey, setStageExportReadinessRetryKey] = useState(0);
  const [setupPanelTab, setSetupPanelTab] = useState<SetupPanelTab>('orientation');
  const [settingsSection, setSettingsSection] = useState<'document' | 'assembly' | 'sequence' | 'advanced'>('document');
  const {
    workbenchRef,
    stepsPaneWidth,
    stepsDrawerHeight,
    stepsDrawerOpen,
    setStepsDrawerOpen,
    isCompactViewport,
    resizingWorkspace,
    setResizingWorkspace,
    resizeWorkspace,
    finishWorkspaceResize,
    resetWorkspaceSize,
    handleWorkspaceResizeKeyDown,
  } = useWorkspaceLayout();
  const [activeSub, setActiveSub] = useState<SubassemblySpec | null>(null);
  const [activeStepIdx, setActiveStepIdx] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [prevMode, setPrevMode] = useState<'grey' | 'transparent'>('grey');
  const [explodeFactor, setExplodeFactor] = useState(1.0);
  const [pickExplodeFactor, setPickExplodeFactor] = useState(0);
  const [pendingUpAxisFrom, setPendingUpAxisFrom] = useState<UpAxisChoice | null>(null);
  const [projectFilter, setProjectFilter] = useState('');
  const [showSettings, setShowSettings] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);
  const [healthHints, setHealthHints] = useState<string[]>([]);
  const [healthData, setHealthData] = useState<HealthInfo | null>(null);
  const advancedMode = true;
  const [dragOverUpload, setDragOverUpload] = useState(false);
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [showBomMetaModal, setShowBomMetaModal] = useState(false);
  const [showSheetPreview, setShowSheetPreview] = useState(false);
  const [showRevDiffModal, setShowRevDiffModal] = useState(false);
  const [showCompareBuildsModal, setShowCompareBuildsModal] = useState(false);
  const [confirmModal, setConfirmModal] = useState<{
    isOpen: boolean;
    title: string;
    scopeSummary: string;
    consequences: string[];
    confirmLabel: string;
    danger?: boolean;
    onConfirm: () => void;
    secondaryAction?: { label: string; onClick: () => void; icon?: React.ReactNode };
    showSecondaryAction?: boolean;
  } | null>(null);
  const [validatingSeq, setValidatingSeq] = useState(false);
  const [autoFixing, setAutoFixing] = useState(false);
  const [autoFixJob, setAutoFixJob] = useState<JobStatus | null>(null);
  const autoFixAbortRef = useRef<AbortController | null>(null);
  const [reachableNextUnitIds, setReachableNextUnitIds] = useState<string[]>([]);
  const [selectedGizmoUnitId, setSelectedGizmoUnitId] = useState<string | null>(null);
  const [gizmoCollisionFree, setGizmoCollisionFree] = useState<boolean | null>(null);
  const [gizmoBlockingParts, setGizmoBlockingParts] = useState<string[]>([]);
  const [hardwareClusters, setHardwareClusters] = useState<
    Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>
  >([]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const thumbCapturedRef = useRef<Set<string>>(new Set());
  const captureCameraRef = useRef<(() => StepCamera | null) | null>(null);
  const gizmoCheckTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const livePathAbortRef = useRef<AbortController | null>(null);
  const livePathSeqRef = useRef(0);
  const uploadTokenRef = useRef(0);
  const openRecentAbortRef = useRef<AbortController | null>(null);
  const variantSwitchAbortRef = useRef<AbortController | null>(null);
  const lastMetadataUndoRef = useRef<{ stepIdx: number; at: number } | null>(null);

  useEffect(() => {
    const closeOpenMenus = (e: Event) => {
      const target = e.target as HTMLElement | null;
      const openDetails = document.querySelectorAll<HTMLDetailsElement>(
        'details.app-header-menu[open], details.variant-actions-menu[open], details.project-card-menu[open]'
      );
      openDetails.forEach((d) => {
        if (target && d.contains(target)) {
          if (
            target.closest(
              '.app-header-menu-panel button, .variant-actions-panel button, .project-card-menu-panel button'
            )
          ) {
            d.removeAttribute('open');
          }
          return;
        }
        d.removeAttribute('open');
      });
    };
    const onMenuKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        document
          .querySelectorAll<HTMLDetailsElement>(
            'details.app-header-menu[open], details.variant-actions-menu[open], details.project-card-menu[open]'
          )
          .forEach((d) => d.removeAttribute('open'));
      }
    };
    document.addEventListener('pointerdown', closeOpenMenus, true);
    document.addEventListener('click', closeOpenMenus);
    window.addEventListener('keydown', onMenuKeyDown);
    return () => {
      document.removeEventListener('pointerdown', closeOpenMenus, true);
      document.removeEventListener('click', closeOpenMenus);
      window.removeEventListener('keydown', onMenuKeyDown);
      if (gizmoCheckTimerRef.current) {
        clearTimeout(gizmoCheckTimerRef.current);
        gizmoCheckTimerRef.current = null;
      }
      livePathAbortRef.current?.abort();
      autoFixAbortRef.current?.abort();
      openRecentAbortRef.current?.abort();
      variantSwitchAbortRef.current?.abort();
    };
  }, []);

  const selectWorkspaceTab = (nextTab: 'steps' | 'tree' | 'mounting') => {
    setTab(nextTab);
    setActivePanelSection('steps');
    if (isCompactViewport) setStepsDrawerOpen(true);
  };

  // Extracted lifecycle, variant, viewport, simulation, and auto-record hooks
  const {
    recentProjects,
    setRecentProjects,
    dirty,
    setDirty,
    saveMsg,
    setSaveMsg,
    importError,
    setImportError,
    lastErrorTelemetry,
    setLastErrorTelemetry,
    trashToast,
    setTrashToast,
    pendingDraft,
    setPendingDraft,
    refreshRecentProjects,
    setApiError,
  } = useProjectLifecycle();

  const {
    sequenceSource,
    setSequenceSource,
    recordedSteps,
    setRecordedSteps,
    undoStack,
    setUndoStack,
    redoStack,
    setRedoStack,
    activeVariantId,
    setActiveVariantId,
    variantBadges,
    setVariantBadges,
    refreshVariants,
    syncVariantsOnSave,
  } = useVariantEditor();

  // Build full recursive maps: leafId -> leaf node, leafId -> containing subassembly (or leaf), default StepPart
  const {
    allLeaves,
    nodeById,
    leafToSubOrUnit,
    defaultPartByUnitId,
    leafMeshIdByLeafId,
    modelDiagMm,
  } = useMemo(() => {
    const leaves: AssemblyNode[] = [];
    const byId = new Map<string, AssemblyNode>();
    const l2sub = new Map<string, AssemblyNode>();
    const dp = new Map<string, StepPart>();
    const lMesh: Record<string, string> = {};
    if (!result) {
      return {
        allLeaves: leaves,
        nodeById: byId,
        leafToSubOrUnit: l2sub,
        defaultPartByUnitId: dp,
        leafMeshIdByLeafId: lMesh,
        modelDiagMm: 1000,
      };
    }
    const walkTree = (node: AssemblyNode, nearestSub: AssemblyNode | null) => {
      byId.set(node.id, node);
      const nextSub = node.node_type === 'subassembly' ? node : nearestSub;
      if (node.node_type === 'part') {
        leaves.push(node);
        l2sub.set(node.id, nextSub ?? node);
        if (node.mesh_id) lMesh[node.id] = node.mesh_id;
      }
      for (const c of node.children) walkTree(c, nextSub);
    };
    for (const u of result.tree.children) walkTree(u, u.node_type === 'subassembly' ? u : null);
    for (const st of result.steps) {
      for (const sp of st.parts) dp.set(sp.unit_id, sp);
    }
    let diag = 1000;
    if (result.tree.bbox) {
      const dx = result.tree.bbox.max[0] - result.tree.bbox.min[0];
      const dy = result.tree.bbox.max[1] - result.tree.bbox.min[1];
      const dz = result.tree.bbox.max[2] - result.tree.bbox.min[2];
      diag = Math.max(100, Math.hypot(dx, dy, dz));
    }
    return {
      allLeaves: leaves,
      nodeById: byId,
      leafToSubOrUnit: l2sub,
      defaultPartByUnitId: dp,
      leafMeshIdByLeafId: lMesh,
      modelDiagMm: diag,
    };
  }, [result]);

  const {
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
    hideUnitLeaves,
    isolateUnitLeaves,
    unhideAllLeaves,
  } = useViewportSelection(nodeById, gatherLeafNodes);

  // C1: Click-to-sequence picking toggle (within unified Steps workspace)
  const [recordMode, setRecordMode] = useState(false);
  const [baseSuggestion, setBaseSuggestion] = useState<{
    unit_id: string | null;
    part_no?: string;
    step_name?: string;
    instance_path?: string;
    volume_mm3?: number;
  } | null>(null);

  // C2: Build-from-scratch playback state
  const [buildPlaybackMode, setBuildPlaybackMode] = useState(false);
  const [buildModeType, setBuildModeType] = useState<'part' | 'step'>('part');
  const [buildCursor, setBuildCursor] = useState(0);
  const buildCursorRef = useRef(0);
  const lastPausedSlotRef = useRef<number | null>(null);
  const [buildPlaying, setBuildPlaying] = useState(false);

  useEffect(() => {
    buildCursorRef.current = buildCursor;
  }, [buildCursor]);
  const [buildSpeed, setBuildSpeed] = useState(1);
  const [buildLoop, setBuildLoop] = useState(false);
  const [buildOverlays, setBuildOverlays] = useState<PlaybackOverlays>({
    arrows: true,
    labels: true,
    titleNote: true,
    counter: true,
    autoFrame: false,
  });

  // Phases 3-5: Independent Kinematic/Static Simulation state
  const [pauseOnViolation, setPauseOnViolation] = useState(true);
  const [colorByVerdict, setColorByVerdict] = useState(true);
  const [showToleranceAmbers, setShowToleranceAmbers] = useState(false);

  const activeSteps = useMemo(() => {
    if (!result) return [];
    if (sequenceSource === 'recorded') return recordedSteps;
    return result.steps;
  }, [result, sequenceSource, recordedSteps]);

  useEffect(() => {
    if (!result || activePanelSection !== 'export') return;
    const controller = new AbortController();
    setStageExportReadinessLoading(true);
    setStageExportReadiness(null);
    setStageExportReadinessError(null);
    fetch(`/api/export/${result.file_hash}/readiness`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sequence_source: sequenceSource,
        variant_id: activeVariantId || null,
        steps: activeSteps,
      }),
      signal: controller.signal,
    })
      .then((response) => {
        if (!response.ok) throw new Error(`Readiness check failed (HTTP ${response.status}).`);
        return response.json() as Promise<ExportReadinessReport>;
      })
      .then((report) => setStageExportReadiness(report))
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setStageExportReadinessError(error instanceof Error ? error.message : 'Could not verify export readiness.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setStageExportReadinessLoading(false);
      });
    return () => controller.abort();
  }, [result, activePanelSection, sequenceSource, activeVariantId, activeSteps, stageExportReadinessRetryKey]);

  const {
    simJob,
    setSimJob,
    simReport,
    setSimReport,
    simBadge,
    setSimBadge,
    showSimPanel,
    setShowSimPanel,
    simTokenRef,
    activeSimulationJobRef,
    lastCompletedSimJobIdRef,
    simulatedFileHashRef,
    handleCancelSimulation,
    handleRunSimulation,
  } = useSimulation(result, activeSteps, sequenceSource, activeVariantId, dirty, (vid, b) => {
    setVariantBadges((prev) => ({ ...prev, [vid]: b }));
  });

  const pushGlobalSnap = () => {
    if (!result) return;
    setUndoStack((prev) => [
      ...prev.slice(-29),
      {
        sequenceSource,
        autoSteps: result.steps,
        recordedSteps,
        settings: result.settings,
        activeVariantId,
        buildVariants: result.build_variants ? [...result.build_variants] : undefined,
      },
    ]);
    setRedoStack([]);
  };

  const pushRecordedSteps = (next: AssemblyStep[], preserveMountingTree = false) => {
    pushGlobalSnap();
    setRecordedSteps(next.map((s, i) => ({ ...s, step_number: i + 1 })));
    setResult((current) =>
      current
        ? {
            ...current,
            mounting_tree: preserveMountingTree ? current.mounting_tree : null,
            state_hash: '',
          }
        : current
    );
    setDirty(true);
    setSaveMsg(null);
  };

  const {
    autoRecordJob,
    setAutoRecordJob,
    autoRecordWarnings,
    setAutoRecordWarnings,
    sequenceDiagnostics,
    setSequenceDiagnostics,
    strategyScores,
    setStrategyScores,
    selectedStrategy,
    setSelectedStrategy,
    rungSummary,
    setRungSummary,
    rawWarningsCount,
    setRawWarningsCount,
    acceptedManualCount,
    setAcceptedManualCount,
    detectedJoints,
    setDetectedJoints,
    forcedPrecedence,
    setForcedPrecedence,
    deadlockSccs,
    setDeadlockSccs,
    validationNote,
    setValidationNote,
    autoRecordTokenRef,
    handleAutoRecord,
  } = useAutoRecord({
    result,
    activeSteps,
    recordedSteps,
    uploadTokenRef,
    onResultUpdated: setResult,
    onActiveVariantUpdated: setActiveVariantId,
    onPushRecordedSteps: pushRecordedSteps,
    onSequenceSourceRecorded: () => setSequenceSource('recorded'),
    onClearHighlights: () => setJustAddedUnitIds(new Set()),
  });
  const capturePngRef = useRef<(() => string | null) | null>(null);

  const applyImportedResult = (resIn: ImportResult) => {
    let hydrated = resIn;
    // Apply user preference defaults when no project.json exists yet
    const prefs = loadUserPreferences();
    if (!hydrated.recorded_sequence) {
      hydrated = {
        ...hydrated,
        units: hydrated.settings.units || prefs.units,
        settings: {
          ...hydrated.settings,
          units: hydrated.settings.units || prefs.units,
          page_size: hydrated.settings.page_size || prefs.page_size,
          include_subassemblies:
            hydrated.settings.include_subassemblies ?? prefs.include_subassemblies,
        },
      };
    }

    setResult(hydrated);
    setPartThumbnails({});
    setActivePanelSection(hydrated.settings.anchor_unit_id ? 'steps' : 'prepare');
    setSetupPanelTab('orientation');
    setTab('steps');
    setStepsDrawerOpen(false);
    setRecordMode(false);
    setBuildPlaybackMode(false);
    setActiveSub(null);
    setDirty(false);
    setPendingUpAxisFrom(null);
    setSaveMsg(null);
    setImportError(null);
    setSequenceDiagnostics([]);
    setStrategyScores([]);
    setSelectedStrategy(null);
    setRungSummary([]);
    setRawWarningsCount(0);
    setAcceptedManualCount(0);
    setDetectedJoints(hydrated.settings.joints ?? []);
    setValidationNote(null);
    setAutoRecordWarnings([]);

    const recSteps = hydrated.recorded_sequence?.steps ?? [];
    setRecordedSteps(recSteps);
    const variants = hydrated.build_variants ?? [];
    const nextActiveVid = hydrated.active_variant_id ?? variants[0]?.variant_id ?? null;
    setActiveVariantId(nextActiveVid);
    const activeBv = variants.find((v) => v.variant_id === nextActiveVid) ?? null;
    if (activeBv && !activeBv.is_baseline) {
      setRecordedSteps(activeBv.steps);
      setSequenceSource('recorded');
    } else if (activeBv && activeBv.is_baseline) {
      setSequenceSource('automatic');
    } else {
      setSequenceSource(recSteps.length > 0 ? 'recorded' : 'automatic');
    }
    fetch(`/api/project/${hydrated.file_hash}/variants`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.badges) setVariantBadges(d.badges);
      })
      .catch(() => {});
    setUndoStack([]);
    setRedoStack([]);
    setJustAddedUnitIds(new Set());
    setHighlightedLeafIds(new Set());
    setHiddenLeafIds(new Set());
    setIsolatedLeafIds(null);
    setSelectedSeqUnitId(null);
    setAutoRecordWarnings([]);
    setAutoRecordJob(null);
    setPendingDraft(null);
    setValidationNote(null);
    setReachableNextUnitIds([]);
    setSelectedGizmoUnitId(null);
    setGizmoCollisionFree(null);
    setGizmoBlockingParts([]);

    fetch(`/api/project/${hydrated.file_hash}/hardware-clusters`)
      .then((r) => r.json())
      .then((d) => setHardwareClusters(Array.isArray(d.clusters) ? d.clusters : []))
      .catch(() => setHardwareClusters([]));

    fetch(`/api/project/${hydrated.file_hash}/draft`)
      .then((r) => r.json())
      .then((d: {
        draft?: ProjectDraft | null;
        backup_draft?: ProjectDraft | null;
        saved_updated_at?: string | null;
        saved_is_newer?: boolean;
      }) => {
        if (d.draft && d.draft.draft_schema_version === 1) {
          setPendingDraft({
            draft: d.draft,
            savedUpdatedAt: d.saved_updated_at ?? null,
            savedIsNewer: !!d.saved_is_newer,
            isBackup: false,
          });
        } else if (
          d.backup_draft &&
          d.backup_draft.draft_schema_version === 1 &&
          (!d.saved_updated_at || new Date(d.backup_draft.saved_at) > new Date(d.saved_updated_at))
        ) {
          setPendingDraft({
            draft: d.backup_draft,
            savedUpdatedAt: d.saved_updated_at ?? null,
            savedIsNewer: false,
            isBackup: true,
          });
        }
      })
      .catch(() => {});

    fetch(`/api/project/${hydrated.file_hash}/base-suggestion`)
      .then((r) => r.json())
      .then((bs) => setBaseSuggestion(bs))
      .catch(() => {});

    const params = new URLSearchParams(window.location.search);
    if (params.get('record') === '1') setRecordMode(true);
    if (params.get('playback') === '1') {
      setRecordMode(false);
      setBuildPlaybackMode(true);
      setBuildCursor(0);
    }
    const stepParam = params.get('step');
    if (stepParam) {
      const targetList = recSteps.length > 0 ? recSteps : hydrated.steps;
      const idx = Math.max(0, Math.min(targetList.length - 1, parseInt(stepParam, 10) - 1));
      if (!Number.isNaN(idx)) setActiveStepIdx(idx);
    } else {
      setActiveStepIdx(null);
    }
  };

  const pollJob = async (jobId: string, token: number) => {
    try {
      while (uploadTokenRef.current === token) {
        const res = await fetch(`/api/jobs/${jobId}`);
        if (!res.ok) throw new Error(`Job status failed (${res.status})`);
        const data: JobStatus = await res.json();
        if (uploadTokenRef.current !== token) break;
        setJob(data);
        if (data.status === 'done' && data.result) {
          applyImportedResult(data.result);
          break;
        }
        if (data.status === 'error' || data.status === 'cancelled') {
          if (data.status === 'error') {
            setImportError(data.error || 'Import failed. Please verify the STEP file is valid AP203/AP214.');
          }
          break;
        }
        await new Promise((r) => setTimeout(r, 300));
      }
    } catch (err) {
      if (uploadTokenRef.current === token) {
        setJob(null);
        setImportError(err instanceof Error ? err.message : 'Lost connection while tracking import job.');
      }
    }
  };

  const copyErrorDetails = async () => {
    const payload = lastErrorTelemetry ?? {
      error_code: 'UNKNOWN',
      detail: importError || 'No error recorded',
      timestamp: new Date().toISOString(),
    };
    const text = JSON.stringify(payload, null, 2);
    try {
      await navigator.clipboard.writeText(text);
      setSaveMsg('Copied error details');
    } catch {
      showConfirmModal({
        title: 'Error Details',
        scopeSummary: text,
        consequences: ['Copy the structured error payload above for bug reporting.'],
        confirmLabel: 'Copy to Clipboard',
        danger: false,
        onConfirm: () => {
          navigator.clipboard.writeText(text).catch(() => {});
        },
      });
    }
  };

  const executeLoadSample = async () => {
    const token = ++uploadTokenRef.current;
    autoRecordTokenRef.current += 1;
    setImportError(null);
    setSequenceDiagnostics([]);
    setStrategyScores([]);
    setSelectedStrategy(null);
    setRungSummary([]);
    setRawWarningsCount(0);
    setAcceptedManualCount(0);
    setDetectedJoints([]);
    setValidationNote(null);
    setAutoRecordWarnings([]);
    const res = await fetch('/api/import-sample', { method: 'POST' });
    const data: JobStatus = await res.json();
    if (!res.ok) {
      setApiError('Failed to load sample', data);
      return;
    }
    setJob(data);
    pollJob(data.job_id, token);
  };

  const loadSample = async () => {
    if (dirty) {
      showConfirmModal({
        title: 'Discard Unsaved Changes?',
        scopeSummary: 'You have unsaved sequence or setting edits.',
        consequences: [
          'All unsaved sequence changes will be lost',
          'Settings changes will be reverted',
        ],
        confirmLabel: 'Discard & Load Sample',
        danger: true,
        onConfirm: () => {
          void executeLoadSample();
        },
        secondaryAction: {
          label: 'Save First',
          onClick: () => {
            void saveProject();
          },
          icon: <Save size={14} />,
        },
        showSecondaryAction: true,
      });
      return;
    }
    await executeLoadSample();
  };

  const showConfirmModal = ({
    title,
    scopeSummary,
    consequences,
    confirmLabel,
    danger = false,
    onConfirm,
    secondaryAction,
    showSecondaryAction = false,
  }: {
    title: string;
    scopeSummary: string;
    consequences: string[];
    confirmLabel: string;
    danger?: boolean;
    onConfirm: () => void;
    secondaryAction?: { label: string; onClick: () => void; icon?: React.ReactNode };
    showSecondaryAction?: boolean;
  }) => {
    setConfirmModal({
      isOpen: true,
      title,
      scopeSummary,
      consequences,
      confirmLabel,
      danger,
      onConfirm,
      secondaryAction,
      showSecondaryAction,
    });
  };

  const executeUploadFile = async (file: File, ext: string) => {
    const token = ++uploadTokenRef.current;
    autoRecordTokenRef.current += 1;
    setImportError(null);
    setSequenceDiagnostics([]);
    setStrategyScores([]);
    setSelectedStrategy(null);
    setRungSummary([]);
    setRawWarningsCount(0);
    setAcceptedManualCount(0);
    setDetectedJoints([]);
    setValidationNote(null);
    setAutoRecordWarnings([]);
    const fd = new FormData();
    fd.append('file', file);
    const endpoint = ext === 'stepasm' ? '/api/project/import-bundle' : '/api/upload';
    try {
      const res = await fetch(endpoint, { method: 'POST', body: fd });
      const rawText = await res.text();
      let data: Record<string, unknown> = {};
      try {
        data = rawText ? JSON.parse(rawText) : {};
      } catch {
        data = {};
      }
      if (!res.ok) {
        setApiError(`Upload rejected (${res.status}).`, data);
        return;
      }
      const jobData = data as unknown as JobStatus;
      setJob(jobData);
      pollJob(jobData.job_id, token);
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'Upload failed.');
    }
  };

  const uploadFile = async (file: File) => {
    const ext = file.name.split('.').pop()?.toLowerCase() || '';
    if (ext !== 'step' && ext !== 'stp' && ext !== 'stepasm') {
      setImportError('Only .step, .stp, or .stepasm files are supported.');
      return;
    }
    if (dirty) {
      showConfirmModal({
        title: 'Discard Unsaved Changes?',
        scopeSummary: 'You have unsaved sequence or setting edits.',
        consequences: [
          'All unsaved sequence changes will be lost',
          'Settings changes will be reverted',
        ],
        confirmLabel: 'Discard & Upload',
        danger: true,
        onConfirm: () => {
          void executeUploadFile(file, ext);
        },
        secondaryAction: {
          label: 'Save First',
          onClick: () => {
            void saveProject();
          },
          icon: <Save size={14} />,
        },
        showSecondaryAction: true,
      });
      return;
    }
    await executeUploadFile(file, ext);
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    await uploadFile(file);
  };

  const executeOpenRecent = async (fileHash: string) => {
    openRecentAbortRef.current?.abort();
    const ctrl = new AbortController();
    openRecentAbortRef.current = ctrl;
    setImportError(null);
    setSequenceDiagnostics([]);
    setStrategyScores([]);
    setSelectedStrategy(null);
    setRungSummary([]);
    setRawWarningsCount(0);
    setAcceptedManualCount(0);
    setDetectedJoints([]);
    setValidationNote(null);
    setAutoRecordWarnings([]);
    try {
      const res = await fetch(`/api/projects/${fileHash}/open`, {
        method: 'POST',
        signal: ctrl.signal,
      });
      if (ctrl.signal.aborted) return;
      if (!res.ok) {
        setImportError('Failed to open cached project.');
        return;
      }
      const data: ImportResult = await res.json();
      if (!ctrl.signal.aborted) applyImportedResult(data);
    } catch (err) {
      if (!ctrl.signal.aborted) {
        setImportError(err instanceof Error ? err.message : 'Failed to open cached project.');
      }
    }
  };

  const handleOpenRecent = async (fileHash: string) => {
    if (dirty) {
      showConfirmModal({
        title: 'Discard Unsaved Changes?',
        scopeSummary: 'You have unsaved sequence or setting edits.',
        consequences: [
          'All unsaved sequence changes will be lost',
          'Settings changes will be reverted',
        ],
        confirmLabel: 'Discard & Open Project',
        danger: true,
        onConfirm: () => {
          void executeOpenRecent(fileHash);
        },
        secondaryAction: {
          label: 'Save First',
          onClick: () => {
            void saveProject();
          },
          icon: <Save size={14} />,
        },
        showSecondaryAction: true,
      });
      return;
    }
    await executeOpenRecent(fileHash);
  };

  const handleDeleteRecent = async (fileHash: string) => {
    const project = recentProjects.find((p) => p.file_hash === fileHash);
    if (!project) return;

    showConfirmModal({
      title: 'Delete Project?',
      scopeSummary: `This will move "${project.assembly_name}" (${project.filename}) to trash.`,
      consequences: [
        'Project cache will be moved to trash folder',
        'Uploaded STEP file will be moved to trash',
        'Can be restored with "Undo Delete" for 10 seconds',
        'Will be permanently deleted on next cache prune',
      ],
      confirmLabel: 'Move to Trash',
      danger: true,
      onConfirm: async () => {
        const res = await fetch(`/api/projects/${fileHash}`, { method: 'DELETE' });
        if (res.ok) {
          setRecentProjects((prev) => prev.filter((p) => p.file_hash !== fileHash));
          thumbCapturedRef.current.delete(fileHash);
          setTrashToast({
            fileHash,
            assemblyName: project.assembly_name,
            filename: project.filename,
          });
        }
      },
    });
  };

  const restoreTrashedProject = async (fileHash: string) => {
    const res = await fetch(`/api/projects/${fileHash}/restore`, { method: 'POST' });
    if (res.ok) {
      setTrashToast(null);
      refreshRecentProjects();
      setSaveMsg('Project restored from trash');
    } else {
      const payload = await res.json().catch(() => null);
      setApiError('Failed to restore project from trash', payload);
    }
  };

  const saveProjectPayload = async (
    nextResult: ImportResult,
    nextRecorded: AssemblyStep[],
    overrideUpAxisAtSave?: UpAxisChoice
  ): Promise<ImportResult | null> => {
    const baseUnit = nextRecorded[0]?.parts[0];
    const recPayload =
      nextRecorded.length > 0
        ? {
            steps: nextRecorded.map((s, i) => ({ ...s, step_number: i + 1 })),
            base_unit_id: baseUnit?.unit_id ?? null,
            base_instance_path: baseUnit?.instance_path ?? null,
            updated_at: new Date().toISOString(),
            raw_steps: nextResult.recorded_sequence?.raw_steps ?? [],
            provenance: nextResult.recorded_sequence?.provenance ?? null,
          }
        : null;
    const syncedVariants: BuildVariant[] = syncVariantsOnSave(nextResult, nextRecorded);
    try {
      const res = await fetch(`/api/project/${nextResult.file_hash}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          schema_version: 2,
          file_hash: nextResult.file_hash,
          filename: nextResult.filename,
          steps: nextResult.steps,
          recorded_sequence: recPayload,
          build_variants: syncedVariants,
          active_variant_id: activeVariantId ?? nextResult.active_variant_id ?? null,
          settings: nextResult.settings,
          up_axis_at_save:
            overrideUpAxisAtSave ?? pendingUpAxisFrom ?? nextResult.settings.up_axis,
        }),
      });
      if (res.ok) {
        const updated: ImportResult = await res.json();
        setResult(updated);
        setActiveVariantId(updated.active_variant_id ?? activeVariantId);
        setRecordedSteps(updated.recorded_sequence?.steps ?? nextRecorded);
        setDirty(false);
        setPendingUpAxisFrom(null);
        setPendingDraft(null);
        setSaveMsg('Saved');
        refreshRecentProjects();
        fetch(`/api/project/${updated.file_hash}/base-suggestion`)
          .then((r) => r.json())
          .then((bs) => setBaseSuggestion(bs))
          .catch(() => {});
        return updated;
      }
      let errMsg = `Save failed (HTTP ${res.status}).`;
      try {
        const errBody = await res.json();
        if (errBody?.detail) errMsg = String(errBody.detail);
      } catch {
        // ignore non-JSON body
      }
      setImportError(errMsg);
      return null;
    } catch (err) {
      setImportError(err instanceof Error ? `Save failed: ${err.message}` : 'Save failed due to network error.');
      return null;
    }
  };

  const saveProject = async (): Promise<boolean | string> => {
    if (!result) return false;
    const updated = await saveProjectPayload(result, recordedSteps);
    if (!updated) return false;
    return updated.state_hash || true;
  };

  const handleUpgradeValidationRules = async () => {
    if (!result) return;
    const upgraded = {
      ...result,
      settings: { ...result.settings, solver_rule_version: 3 },
    };
    setResult(upgraded);
    setDirty(true);
    const saved = await saveProjectPayload(upgraded, recordedSteps);
    if (saved) {
      setValidationNote('Current validation rules enabled. No joints were guessed or added.');
    }
  };

  const resetProject = async () => {
    if (!result) return;
    showConfirmModal({
      title: 'Reset Full Project?',
      scopeSummary: 'This will permanently delete the project file and all custom settings.',
      consequences: [
        'project.json will be deleted',
        'All role_overrides, joints, learned_rules will be lost',
        'Draft will be deleted',
        'Settings will be reset to defaults',
        'Auto sequence will be regenerated from scratch',
        'This action CANNOT be undone',
      ],
      confirmLabel: 'Reset Full Project',
      danger: true,
      onConfirm: async () => {
        if (!result) return;
        const res = await fetch(`/api/project/${result.file_hash}/reset`, { method: 'POST' });
        if (res.ok) {
          const updated: ImportResult = await res.json();
          setResult(updated);
          setRecordedSteps([]);
          setSequenceSource('automatic');
          setActiveSub(null);
          setActiveStepIdx(null);
          setSelectedId(null);
          setHoveredId(null);
          setHighlightedLeafIds(new Set());
          setHiddenLeafIds(new Set());
          setIsolatedLeafIds(null);
          setJustAddedUnitIds(new Set());
          setSelectedSeqUnitId(null);
          setAutoRecordWarnings([]);
          setUndoStack([]);
          setRedoStack([]);
          setDirty(false);
          setSaveMsg('Reset');
        }
      },
      secondaryAction: {
        label: 'Save Snapshot First',
        onClick: () => saveProject(),
        icon: <Save size={14} />,
      },
      showSecondaryAction: true,
    });
  };

  const handleQuickRotateUpAxis = async (nextAxis: UpAxisChoice): Promise<ImportResult | null> => {
    if (!result) return null;
    const prevAxis = result.settings.up_axis;
    if (nextAxis === prevAxis) return result;
    try {
      const recPayload =
        recordedSteps.length > 0 || result.recorded_sequence
          ? {
              steps: recordedSteps.map((s, i) => ({ ...s, step_number: i + 1 })),
              base_unit_id:
                result.recorded_sequence?.base_unit_id ??
                recordedSteps[0]?.parts[0]?.unit_id ??
                null,
              base_instance_path:
                result.recorded_sequence?.base_instance_path ??
                recordedSteps[0]?.parts[0]?.instance_path ??
                null,
              updated_at: new Date().toISOString(),
              raw_steps: result.recorded_sequence?.raw_steps ?? [],
              raw_steps_ref: result.recorded_sequence?.raw_steps_ref ?? null,
              provenance: result.recorded_sequence?.provenance ?? null,
            }
          : null;
      const res = await fetch(`/api/project/${result.file_hash}/orient`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          prev_up_axis: prevAxis,
          next_up_axis: nextAxis,
          steps: result.steps,
          recorded_sequence: recPayload,
          settings: result.settings,
        }),
      });
      if (res.ok) {
        const rotated: ImportResult = await res.json();
        setResult(rotated);
        if (rotated.recorded_sequence?.steps) {
          setRecordedSteps(rotated.recorded_sequence.steps);
        }
        setPendingUpAxisFrom(null);
        setDirty(true);
        setSaveMsg(`Rotated to ${nextAxis} (Save to persist)`);
        return rotated;
      }
    } catch {
      // fall through to local fallback
    }
    const patched: ImportResult = {
      ...result,
      settings: { ...result.settings, up_axis: nextAxis },
    };
    setPendingUpAxisFrom((savedAxis) => savedAxis ?? prevAxis);
    setResult(patched);
    setDirty(true);
    setSaveMsg('Orientation changed. Save to apply.');
    return patched;
  };

  const handleRecomputeDirections = async () => {
    if (!result) return;
    if (dirty) await saveProject();
    const res = await fetch(`/api/project/${result.file_hash}/recompute-directions`, { method: 'POST' });
    if (res.ok) {
      const updated: ImportResult = await res.json();
      setResult(updated);
      setRecordedSteps(updated.recorded_sequence?.steps ?? []);
      setSaveMsg('Directions updated');
    }
  };

  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty]);

  const performUndo = () => {
    if (!result || undoStack.length === 0) return;
    const prevSnap = undoStack[undoStack.length - 1];
    const curSnap: GlobalUndoEntry = {
      sequenceSource,
      autoSteps: result.steps,
      recordedSteps,
      settings: result.settings,
      activeVariantId,
      buildVariants: result.build_variants ? [...result.build_variants] : undefined,
    };
    setRedoStack((r) => [...r.slice(-29), curSnap]);
    setUndoStack((u) => u.slice(0, -1));
    setSequenceSource(prevSnap.sequenceSource);
    if (prevSnap.activeVariantId !== undefined) {
      setActiveVariantId(prevSnap.activeVariantId);
    }
    const nextSettings = prevSnap.settings ?? result.settings;
    setResult({
      ...result,
      steps: prevSnap.autoSteps,
      build_variants: prevSnap.buildVariants ?? result.build_variants,
      active_variant_id: prevSnap.activeVariantId !== undefined ? prevSnap.activeVariantId : result.active_variant_id,
      settings: nextSettings,
      units: nextSettings.units,
      assembly_name: nextSettings.assembly_name_override || result.raw_assembly_name || result.assembly_name,
    });
    setRecordedSteps(prevSnap.recordedSteps);
    setDirty(true);
    setSaveMsg(null);
  };

  const performRedo = () => {
    if (!result || redoStack.length === 0) return;
    const nxtSnap = redoStack[redoStack.length - 1];
    const curSnap: GlobalUndoEntry = {
      sequenceSource,
      autoSteps: result.steps,
      recordedSteps,
      settings: result.settings,
      activeVariantId,
      buildVariants: result.build_variants ? [...result.build_variants] : undefined,
    };
    setUndoStack((u) => [...u.slice(-29), curSnap]);
    setRedoStack((r) => r.slice(0, -1));
    setSequenceSource(nxtSnap.sequenceSource);
    if (nxtSnap.activeVariantId !== undefined) {
      setActiveVariantId(nxtSnap.activeVariantId);
    }
    const nextSettings = nxtSnap.settings ?? result.settings;
    setResult({
      ...result,
      steps: nxtSnap.autoSteps,
      build_variants: nxtSnap.buildVariants ?? result.build_variants,
      active_variant_id: nxtSnap.activeVariantId !== undefined ? nxtSnap.activeVariantId : result.active_variant_id,
      settings: nextSettings,
      units: nextSettings.units,
      assembly_name: nextSettings.assembly_name_override || result.raw_assembly_name || result.assembly_name,
    });
    setRecordedSteps(nxtSnap.recordedSteps);
    setDirty(true);
    setSaveMsg(null);
  };

  useKeyboardShortcuts({
    result,
    selectedId,
    undoStack,
    redoStack,
    onClearSelection: () => {
      setHighlightedLeafIds(new Set());
      setSelectedId(null);
      setSelectedSeqUnitId(null);
    },
    onCloseHelp: () => setShowHelpModal(false),
    onToggleHelp: () => setShowHelpModal((v) => !v),
    onUndo: performUndo,
    onRedo: performRedo,
    onFitSelected: () => setFitSelectedSeq((s) => s + 1),
    onHideSelected: (id) => setHiddenLeafIds((prev) => new Set([...prev, id])),
    onIsolateSelected: (id) => setIsolatedLeafIds(new Set([id])),
    onShowAll: () => {
      setHiddenLeafIds(new Set());
      setIsolatedLeafIds(null);
    },
  });

  useDraftAutosave({
    result,
    dirty,
    hasPendingDraft: Boolean(pendingDraft),
    sequenceSource,
    recordedSteps,
    activeVariantId,
    syncVariantsOnSave,
    undoStack,
    redoStack,
  });

  const copyDiagnostics = async () => {
    const payload = {
      copied_at: new Date().toISOString(),
      user_agent: navigator.userAgent,
      viewport: { width: window.innerWidth, height: window.innerHeight },
      health: healthData,
      health_hints: healthHints,
      import_error: importError,
      last_job: job ? { job_id: job.job_id, status: job.status, stage: job.stage, error: job.error } : null,
      project: result
        ? {
            file_hash: result.file_hash,
            filename: result.filename,
            parser_version: result.parser_version,
            total_instances: result.total_instances,
            unique_parts: result.unique_parts,
            subassembly_count: result.subassembly_count,
            steps_count: result.steps.length,
            recorded_steps_count: recordedSteps.length,
            up_axis: result.settings.up_axis,
            units: result.settings.units,
            page_size: result.settings.page_size,
          }
        : null,
    };
    const json = JSON.stringify(payload, null, 2);
    try {
      await navigator.clipboard.writeText(json);
      setSaveMsg('Copied diagnostics');
    } catch {
      // Fallback: show a modal with the JSON that can be copied
      showConfirmModal({
        title: 'Copy Diagnostics',
        scopeSummary: 'Click the button below to copy the diagnostics JSON to clipboard.',
        consequences: [
          'JSON will be selected for easy copying',
          'Press Ctrl+C (Cmd+C on Mac) to copy',
        ],
        confirmLabel: 'Copy to Clipboard',
        danger: false,
        onConfirm: () => {
          navigator.clipboard.writeText(json).then(
            () => setSaveMsg('Copied diagnostics'),
            () => setSaveMsg('Failed to copy')
          );
        },
        secondaryAction: {
          label: 'Close',
          onClick: () => {},
        },
        showSecondaryAction: true,
      });
    }
  };

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then((d: HealthInfo) => {
        setHealthData(d);
        if (Array.isArray(d.remediation_hints)) setHealthHints(d.remediation_hints);
      })
      .catch(() => {});
    refreshRecentProjects();
    const params = new URLSearchParams(window.location.search);
    if (params.get('autoload') === '1') {
      loadSample();
    }
  }, []);

  const isExportRunning = Boolean(
    exportJob && exportJob.status !== 'done' && exportJob.status !== 'error' && exportJob.status !== 'cancelled'
  );
  const variantsList = result?.build_variants ?? [];
  const activeVariant = variantsList.find((v) => v.variant_id === activeVariantId) ?? variantsList[0] ?? null;

  const handleSelectVariant = async (nextVid: string) => {
    if (!result || isExportRunning) return;
    const bv = (result.build_variants ?? []).find((v) => v.variant_id === nextVid);
    if (!bv) return;
    const applyVariantLocally = (hydratedRes: ImportResult) => {
      const targetBv = (hydratedRes.build_variants ?? []).find((v) => v.variant_id === nextVid) ?? bv;
      setResult({
        ...hydratedRes,
        steps: targetBv.is_baseline && targetBv.steps.length > 0 ? targetBv.steps : hydratedRes.steps,
        active_variant_id: nextVid,
      });
      setActiveVariantId(nextVid);
      if (targetBv.is_baseline) {
        setSequenceSource('automatic');
      } else {
        setRecordedSteps(targetBv.steps);
        setSequenceSource('recorded');
      }
      if (Array.isArray(targetBv.strategy_alternatives) && targetBv.strategy_alternatives.length > 0) {
        setStrategyScores(targetBv.strategy_alternatives);
      }
      setActiveStepIdx(null);
    };
    if (!dirty) {
      variantSwitchAbortRef.current?.abort();
      const ctrl = new AbortController();
      variantSwitchAbortRef.current = ctrl;
      try {
        const res = await fetch(`/api/project/${result.file_hash}/variants/${encodeURIComponent(nextVid)}`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ set_active: true }),
          signal: ctrl.signal,
        });
        if (ctrl.signal.aborted) return;
        if (res.ok) {
          const data = await res.json();
          if (ctrl.signal.aborted) return;
          applyVariantLocally(data.result as ImportResult);
          void refreshVariants(result.file_hash);
          const badgeRes = await fetch(
            `/api/project/${result.file_hash}/simulation-badge?variant_id=${encodeURIComponent(nextVid)}`,
            { signal: ctrl.signal }
          );
          if (!ctrl.signal.aborted && badgeRes.ok) setSimBadge(await badgeRes.json());
          return;
        }
      } catch {
        if (ctrl.signal.aborted) return;
      }
    }
    const syncedVariants = dirty ? syncVariantsOnSave(result, recordedSteps) : result.build_variants;
    applyVariantLocally({ ...result, build_variants: syncedVariants, active_variant_id: nextVid });
  };

  const handleCreateVariant = async (name: string, sourceMode: 'duplicate' | 'baseline' | 'empty') => {
    if (!result || isExportRunning) return;
    if (dirty) await saveProject();
    const res = await fetch(`/api/project/${result.file_hash}/variants`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name,
        source_mode: sourceMode,
        source_variant_id: activeVariantId,
        set_active: true,
      }),
    });
    if (res.ok) {
      const data = await res.json();
      const updated = data.result as ImportResult;
      const created = data.variant as BuildVariant;
      setResult(updated);
      setActiveVariantId(created.variant_id);
      setRecordedSteps(created.steps);
      setSequenceSource(created.is_baseline ? 'automatic' : 'recorded');
      setDirty(false);
      setSaveMsg(`Created build "${created.name}"`);
      void refreshVariants(result.file_hash);
    } else {
      setApiError('Failed to create build variant', await res.json().catch(() => null));
    }
  };

  const handleRenameVariant = async (vid: string, name: string) => {
    if (!result || !name.trim() || isExportRunning) return;
    const res = await fetch(`/api/project/${result.file_hash}/variants/${encodeURIComponent(vid)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim() }),
    });
    if (res.ok) {
      const data = await res.json();
      setResult(data.result as ImportResult);
      setSaveMsg(`Renamed build to "${name.trim()}"`);
    } else {
      setApiError('Failed to rename build variant', await res.json().catch(() => null));
    }
  };

  const handleDeleteVariant = (vid: string) => {
    if (!result || isExportRunning) return;
    const target = (result.build_variants ?? []).find((v) => v.variant_id === vid);
    if (!target || (result.build_variants ?? []).length <= 1) return;
    showConfirmModal({
      title: 'Delete Build Variant?',
      scopeSummary: `Delete "${target.name}" (${target.steps.length} steps)?`,
      consequences: [
        'This variant and its isolated simulation report will be removed',
        'Other build variants and the shared CAD model remain intact',
      ],
      confirmLabel: 'Delete Build',
      danger: true,
      onConfirm: async () => {
        const res = await fetch(`/api/project/${result.file_hash}/variants/${encodeURIComponent(vid)}`, {
          method: 'DELETE',
        });
        if (res.ok) {
          const data = await res.json();
          const updated = data.result as ImportResult;
          const nextVid = updated.active_variant_id ?? updated.build_variants?.[0]?.variant_id ?? null;
          const nextBv = (updated.build_variants ?? []).find((v) => v.variant_id === nextVid);
          setResult(updated);
          setActiveVariantId(nextVid);
          if (nextBv && !nextBv.is_baseline) {
            setRecordedSteps(nextBv.steps);
            setSequenceSource('recorded');
          } else {
            setSequenceSource('automatic');
          }
          setSaveMsg(`Deleted build "${target.name}"`);
          void refreshVariants(result.file_hash);
        } else {
          setApiError('Failed to delete build variant', await res.json().catch(() => null));
        }
      },
    });
  };

  useEffect(() => {
    if (!isPlaying || activeSteps.length === 0) return;
    const timer = setInterval(() => {
      setActiveStepIdx((prev) => {
        if (prev === null) return 0;
        if (prev + 1 >= activeSteps.length) {
          setIsPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 1800);
    return () => clearInterval(timer);
  }, [isPlaying, activeSteps]);

  const activeStep = useMemo(() => {
    if (activeStepIdx === null) return null;
    return activeSteps[activeStepIdx] ?? null;
  }, [activeSteps, activeStepIdx]);

  const previousLeafIds = useMemo(() => {
    const ids = new Set<string>();
    if (activeStepIdx === null) return ids;
    for (let i = 0; i < activeStepIdx; i++) {
      for (const sp of activeSteps[i]?.parts ?? []) {
        for (const lid of sp.leaf_ids) ids.add(lid);
      }
    }
    return ids;
  }, [activeSteps, activeStepIdx]);

  const constraintOptions = useMemo(() => {
    const options = new Map<string, string>();
    for (const leaf of allLeaves) {
      const reference = leaf.part_no || leaf.step_name;
      if (reference) options.set(reference, reference);
    }
    return Array.from(options, ([value, label]) => ({ value, label })).sort((a, b) =>
      a.label.localeCompare(b.label)
    );
  }, [allLeaves]);

  const updateActiveSteps = (nextSteps: AssemblyStep[], recordUndo = true) => {
    if (!result) return;
    const renumbered = nextSteps.map((s, idx) => ({ ...s, step_number: idx + 1 }));
    if (sequenceSource === 'recorded') {
      if (recordUndo) pushRecordedSteps(renumbered);
      else {
        setRecordedSteps(renumbered);
        setResult((current) =>
          current ? { ...current, mounting_tree: null, state_hash: '' } : current
        );
        setDirty(true);
        setSaveMsg(null);
      }
    } else {
      if (recordUndo) pushGlobalSnap();
      setResult((current) =>
        current ? { ...current, steps: renumbered, mounting_tree: null, state_hash: '' } : current
      );
      setDirty(true);
      setSaveMsg(null);
    }
  };

  const getObstacleIdsForPart = (stepsList: AssemblyStep[], stepIdx: number, unitId: string): string[] => {
    const prior = stepsList.slice(0, stepIdx).flatMap((s) => s.parts.map((pp) => pp.unit_id));
    const curParts = stepsList[stepIdx]?.parts ?? [];
    const pIdx = curParts.findIndex((p) => p.unit_id === unitId);
    const sameStepPrior = pIdx > 0 ? curParts.slice(0, pIdx).map((pp) => pp.unit_id) : [];
    return [...prior, ...sameStepPrior];
  };

  const runLivePathCheck = (
    fileHash: string,
    stepsList: AssemblyStep[],
    stepIdx: number,
    unitId: string,
    removeDir: [number, number, number]
  ) => {
    livePathAbortRef.current?.abort();
    const controller = new AbortController();
    livePathAbortRef.current = controller;
    const reqSeq = ++livePathSeqRef.current;
    const obs = getObstacleIdsForPart(stepsList, stepIdx, unitId);
    fetch(`/api/project/${fileHash}/check-path`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        unit_id: unitId,
        remove_dir: removeDir,
        obstacle_unit_ids: obs,
        settings: result?.settings ?? null,
        allow_empty_obstacles: true,
      }),
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d) => {
        if (controller.signal.aborted || livePathSeqRef.current !== reqSeq) return;
        setGizmoCollisionFree(!!d.collision_free);
        setGizmoBlockingParts(Array.isArray(d.blocking_part_nos) ? d.blocking_part_nos : []);
      })
      .catch(() => {});
  };

  // Bidirectional locate: highlight a part across 3D viewport + step cards + rows.
  // Single click = highlight only (no camera move). fitCamera=true is used by
  // double-click / 'F' / search result / locate icon to fly the camera.
  const handleLocatePart = (
    unitId: string | null,
    fitCamera = false,
    source: '3d' | 'card' | 'search' = 'card'
  ) => {
    if (!result) return;
    setLocateUnitId(unitId);
    setSelectedId(unitId);
    setLocateSource(source);
    if (!unitId) {
      setLocatedLeafIds(new Set());
      setLocateStepIdx(null);
      setLocateStepTitle(null);
      setHighlightedLeafIds(new Set());
      setSelectedSeqUnitId(null);
      return;
    }
    const node = nodeById.get(unitId);
    const leafIds: string[] = node ? gatherLeafNodes(node).map((n) => n.id) : [unitId];
    const lidSet = new Set(leafIds);
    setLocatedLeafIds(lidSet);
    setSelectedSeqUnitId(null);
    // Find which step (if any) this part belongs to in the active sequence.
    let foundStep: number | null = null;
    let foundTitle: string | null = null;
    for (let s = 0; s < activeSteps.length; s++) {
      for (const p of activeSteps[s].parts) {
        if (p.leaf_ids.some((lid) => lidSet.has(lid))) {
          foundStep = s;
          foundTitle = activeSteps[s].title;
          break;
        }
      }
      if (foundStep !== null) break;
    }
    setLocateStepIdx(foundStep);
    setLocateStepTitle(foundStep === null ? null : foundTitle);
    if (foundStep !== null && !buildPlaybackMode) {
      setActiveSub(null);
      setActiveStepIdx(foundStep);
      if (source === '3d' || source === 'search') {
        setActivePanelSection('steps');
        setTab('steps');
      }
    }
    if (fitCamera) setFitSelectedSeq((s) => s + 1);
  };

  const locatePartLabel = locateUnitId
    ? nodeById.get(locateUnitId)?.part_no || nodeById.get(locateUnitId)?.step_name || null
    : null;

  const handleFitSelected = () => {
    if (!locateUnitId) return;
    setFitSelectedSeq((s) => s + 1);
  };

  const handleClearLocate = () => {
    handleLocatePart(null, false, 'card');
  };

  const handleValidateSequence = async () => {
    if (!result || activeSteps.length === 0) return;
    setValidatingSeq(true);
    setValidationNote(null);
    setRungSummary([]);
    try {
      const currentRecProv = result.recorded_sequence?.provenance ?? null;
      const res = await fetch(`/api/project/${result.file_hash}/validate-sequence`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          steps: activeSteps,
          settings: result.settings,
          run_spec: currentRecProv?.run_spec ?? null,
          is_manual_edit: Boolean(currentRecProv),
        }),
      });
      if (!res.ok) {
        let detail = `Sequence validation failed (HTTP ${res.status}).`;
        try {
          const error = await res.json();
          if (error?.detail) detail = String(error.detail);
        } catch {
          // Keep the HTTP status when the server does not return JSON.
        }
        throw new Error(detail);
      }
      const data = await res.json();
      const normalizedSteps = data.steps.map((step: AssemblyStep, index: number) => ({
        ...step,
        step_number: index + 1,
      }));
      updateActiveSteps(normalizedSteps);
      if (data.provenance) {
        setResult((prev) =>
          prev
            ? {
                ...prev,
                recorded_sequence: prev.recorded_sequence
                  ? { ...prev.recorded_sequence, provenance: data.provenance }
                  : { steps: normalizedSteps, provenance: data.provenance },
              }
            : prev
        );
      }
      const sup = data.support_warnings ?? [];
      const ilk = data.interlock_warnings ?? [];
      const reachIds: string[] = Array.isArray(data.reachable_next_unit_ids) ? data.reachable_next_unit_ids : [];
      const diags: SequenceDiagnosticIssue[] = Array.isArray(data.diagnostics) ? data.diagnostics : [];
      setReachableNextUnitIds(reachIds);
      setAutoRecordWarnings([]);
      setSequenceDiagnostics(diags);
      setRawWarningsCount(Number(data.raw_warnings_count ?? sup.length + ilk.length));
      setAcceptedManualCount(Number(data.accepted_manual_count ?? 0));
      if (Array.isArray(data.joints)) setDetectedJoints(data.joints);
      setForcedPrecedence(Array.isArray(data.forced_precedence) ? data.forced_precedence : []);
      setDeadlockSccs(Array.isArray(data.deadlock_sccs) ? data.deadlock_sccs : []);
      const unres = Number(data.unresolved_count ?? diags.filter((d) => d.severity !== 'info').length);
      if (unres === 0) {
        setValidationNote(
          reachIds.length > 0
            ? `Validated ${normalizedSteps.length} steps: 0 unresolved issues (${reachIds.length} next part(s) reachable).`
            : `Validated ${normalizedSteps.length} steps: all checks clear.`
        );
      } else {
        setValidationNote(
          `Validated: ${unres} root issue(s) (${sup.length} support, ${ilk.length} clearance).`
        );
      }
    } catch (error) {
      setValidationNote(
        error instanceof Error ? error.message : 'Sequence validation failed. Please retry.'
      );
    } finally {
      setValidatingSeq(false);
    }
  };

  const handleAutoFixSequence = async () => {
    if (!result || activeSteps.length === 0) return;
    autoFixAbortRef.current?.abort();
    const ctrl = new AbortController();
    autoFixAbortRef.current = ctrl;
    setAutoFixing(true);
    setAutoFixJob(null);
    try {
      const res = await fetch(`/api/project/${result.file_hash}/auto-fix-job`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: ctrl.signal,
        body: JSON.stringify({
          steps: activeSteps,
          settings: result.settings,
          variant_id: activeVariantId,
          sequence_source: sequenceSource,
          run_spec: result.recorded_sequence?.provenance?.run_spec ?? null,
          simulation_job_id: simJob?.job_id || lastCompletedSimJobIdRef.current || null,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err?.detail || `Auto-Fix failed (HTTP ${res.status}).`);
      }
      const jobInit: JobStatus = await res.json();
      setAutoFixJob(jobInit);

      let data: Record<string, any> | null = null;
      while (!ctrl.signal.aborted) {
        const jr = await fetch(`/api/jobs/${jobInit.job_id}`, { signal: ctrl.signal });
        if (!jr.ok) {
          throw new Error(`Auto-Fix status check failed (HTTP ${jr.status}).`);
        }
        const jd: JobStatus = await jr.json();
        setAutoFixJob(jd);
        if (jd.status === 'done') {
          const rr = await fetch(`/api/jobs/${jobInit.job_id}/auto-fix-result`, { signal: ctrl.signal });
          if (!rr.ok) throw new Error('Auto-Fix result could not be loaded.');
          data = await rr.json();
          break;
        }
        if (jd.status === 'cancelled') {
          setValidationNote('Auto-Fix cancelled.');
          setSaveMsg('Auto-Fix cancelled');
          return;
        }
        if (jd.status === 'error') {
          throw new Error(jd.error || 'Auto-Fix failed. Please retry.');
        }
        await new Promise((r) => setTimeout(r, 250));
      }
      if (!data) return;
      const normalizedSteps = (data.steps ?? []).map((step: AssemblyStep, index: number) => ({
        ...step,
        step_number: index + 1,
      }));
      updateActiveSteps(normalizedSteps);
      if (data.provenance) {
        setResult((prev) =>
          prev
            ? {
                ...prev,
                recorded_sequence: prev.recorded_sequence
                  ? { ...prev.recorded_sequence, provenance: data.provenance }
                  : { steps: normalizedSteps, provenance: data.provenance },
              }
            : prev
        );
      }
      const sup = data.support_warnings ?? [];
      const ilk = data.interlock_warnings ?? [];
      const reachIds: string[] = Array.isArray(data.reachable_next_unit_ids) ? data.reachable_next_unit_ids : [];
      const diags: SequenceDiagnosticIssue[] = Array.isArray(data.diagnostics) ? data.diagnostics : [];
      setReachableNextUnitIds(reachIds);
      setAutoRecordWarnings([]);
      setSequenceDiagnostics(diags);
      setRungSummary(Array.isArray(data.rung_summary) ? data.rung_summary : []);
      setRawWarningsCount(Number(data.raw_warnings_count ?? sup.length + ilk.length));
      setAcceptedManualCount(Number(data.accepted_manual_count ?? 0));
      if (Array.isArray(data.joints)) setDetectedJoints(data.joints);
      setForcedPrecedence(Array.isArray(data.forced_precedence) ? data.forced_precedence : []);
      setDeadlockSccs(Array.isArray(data.deadlock_sccs) ? data.deadlock_sccs : []);
      const fixedDirs = Number(data.fixed_directions ?? 0);
      const movedParts = Number(data.reordered_parts ?? 0);
      const unres = Number(data.unresolved_count ?? diags.filter((d) => d.severity !== 'info').length);
      setValidationNote(
        `Auto-Fix: updated ${fixedDirs} vector(s), reordered ${movedParts} part(s) — ${unres} unresolved root issue(s).`
      );
      setSaveMsg(`Auto-Fix complete (${unres} root issue(s) remaining)`);
    } catch (error) {
      if (ctrl.signal.aborted) return;
      setValidationNote(
        error instanceof Error ? error.message : 'Auto-Fix failed. Please retry.'
      );
    } finally {
      setAutoFixing(false);
    }
  };

  const handleAcceptManualInsertion = (stepNumber: number, unitId: string, reason?: string | null) => {
    if (!result) return;
    const targetReason = (reason && reason.trim()) || 'Accepted angled / 2-segment manual installation';
    const matchedDiag = sequenceDiagnostics.find(
      (d) => d.step_number === stepNumber && d.unit_id === unitId && d.kind !== 'support'
    );
    const blockerIdStr =
      (matchedDiag?.blocked_by_ids ?? matchedDiag?.blocked_by ?? [])
        .slice(0, 3)
        .sort()
        .join(',');
    const targetStep = activeSteps.find((s) => s.step_number === stepNumber);
    const targetPartNo =
      matchedDiag?.part_no || targetStep?.parts.find((p) => p.unit_id === unitId)?.part_no || '';
    const acceptUnitIds = new Set<string>([unitId]);
    if (matchedDiag && targetPartNo) {
      for (const st of activeSteps) {
        if (st.step_number !== stepNumber) continue;
        for (const p of st.parts) {
          if (p.part_no === targetPartNo && !p.manual_insertion) {
            acceptUnitIds.add(p.unit_id);
          }
        }
      }
    }
    let acceptedPartNo = '';
    const nextSteps = activeSteps.map((st) => {
      if (st.step_number !== stepNumber) return st;
      let changed = false;
      const parts = st.parts.map((p) => {
        if (!acceptUnitIds.has(p.unit_id)) return p;
        changed = true;
        acceptedPartNo = p.part_no;
        const rd = p.remove_dir.map((v) => Math.round(v * 1000) / 1000);
        const fp = `${p.unit_id}|${rd[0]},${rd[1]},${rd[2]}|${blockerIdStr}`;
        return {
          ...p,
          manual_insertion: true,
          manual_reason: p.manual_reason || targetReason,
          manual_fingerprint: fp,
        };
      });
      if (!changed) return st;
      const noteLine = `Manual insertion: ${acceptedPartNo} — ${targetReason}`;
      const nextNotes = st.notes?.includes(noteLine)
        ? st.notes
        : st.notes
        ? `${st.notes} [${noteLine}]`
        : noteLine;
      return { ...st, source: 'manual' as const, notes: nextNotes, parts };
    });
    updateActiveSteps(nextSteps);
    setSequenceDiagnostics((prev) =>
      prev.filter((d) => !(d.step_number === stepNumber && d.unit_id === unitId && d.kind !== 'support'))
    );
    setAcceptedManualCount((c) => c + 1);
    setSaveMsg(`Accepted manual insertion for ${acceptedPartNo || 'part'} (documented in SOP notes)`);
  };

  const handleIgnoreDiagnostic = (issueKey: string) => {
    if (!result || !issueKey) return;
    const prev = result.settings.ignored_qa_keys ?? [];
    if (prev.includes(issueKey)) return;
    updateSettings({ ignored_qa_keys: [...prev, issueKey] });
    setSaveMsg('Warning ignored (can be restored under Ignored warnings)');
  };

  const handleRestoreIgnoredIssue = (issueKey: string) => {
    if (!result || !issueKey) return;
    const prev = result.settings.ignored_qa_keys ?? [];
    updateSettings({ ignored_qa_keys: prev.filter((k) => k !== issueKey) });
  };

  const handleSetDiagnosticPartDir = (
    stepNumber: number,
    unitId: string,
    dir: [number, number, number]
  ) => {
    if (!result) return;
    const stepIdx = activeSteps.findIndex((s) => s.step_number === stepNumber);
    if (stepIdx < 0) return;
    const nextSteps = activeSteps.map((st, idx) => {
      if (idx !== stepIdx) return st;
      return {
        ...st,
        source: 'manual' as const,
        parts: st.parts.map((p) =>
          p.unit_id === unitId
            ? { ...p, remove_dir: dir, explode_override: true, collision_checked: false, collision_free: false }
            : p
        ),
      };
    });
    updateActiveSteps(nextSteps);
    setSelectedGizmoUnitId(unitId);
    runLivePathCheck(result.file_hash, nextSteps, stepIdx, unitId, dir);
    setSaveMsg(`Updated direction for ${unitId} in S${stepNumber} (checking path in 3D)`);
  };

  const handleMoveDiagnosticPart = (
    fromStepNumber: number,
    unitId: string,
    targetStepNumber: number | 'new_after'
  ) => {
    if (!result) return;
    const srcIdx = activeSteps.findIndex((s) => s.step_number === fromStepNumber);
    if (srcIdx < 0) return;
    const srcStep = activeSteps[srcIdx];
    const partToMove = srcStep.parts.find((p) => p.unit_id === unitId);
    if (!partToMove) return;

    let working = activeSteps.map((st, idx) =>
      idx === srcIdx ? { ...st, source: 'manual' as const, parts: st.parts.filter((p) => p.unit_id !== unitId) } : st
    );
    let nextActiveIdx = srcIdx;
    if (targetStepNumber === 'new_after') {
      const insertAt = Math.min(working.length, srcIdx + 1);
      const newStep: AssemblyStep = {
        ...srcStep,
        step_number: insertAt + 1,
        title: `Step ${insertAt + 1} - Split from S${fromStepNumber}`,
        parts: [partToMove],
        source: 'manual',
        locked: false,
      };
      working = [...working.slice(0, insertAt), newStep, ...working.slice(insertAt)];
      nextActiveIdx = insertAt;
    } else {
      const dstIdx = working.findIndex((s) => s.step_number === targetStepNumber);
      if (dstIdx < 0) return;
      working = working.map((st, idx) =>
        idx === dstIdx ? { ...st, source: 'manual' as const, parts: [...st.parts, partToMove] } : st
      );
      nextActiveIdx = dstIdx;
    }
    const cleaned = working
      .filter((st) => st.parts.length > 0 || st.locked)
      .map((st, idx) => ({ ...st, step_number: idx + 1 }));
    updateActiveSteps(cleaned);
    setActiveStepIdx(Math.min(Math.max(0, nextActiveIdx), Math.max(0, cleaned.length - 1)));
    setHighlightedLeafIds(new Set(partToMove.leaf_ids));
    setSelectedId(partToMove.leaf_ids[0] ?? null);
    setFitSelectedSeq((s) => s + 1);
    setSaveMsg(
      targetStepNumber === 'new_after'
        ? `Split ${partToMove.part_no} into a new step after S${fromStepNumber}`
        : `Moved ${partToMove.part_no} from S${fromStepNumber} to S${targetStepNumber}`
    );
  };

  const handleConfirmJointGroup = (groupKey: string, confirmed: boolean) => {
    if (!result) return;
    const baseJoints = detectedJoints.length > 0 ? detectedJoints : result.settings.joints ?? [];
    const nextJoints = baseJoints.map((j) => (j.group_key === groupKey ? { ...j, confirmed } : j));
    setDetectedJoints(nextJoints);
    updateSettings({ joints: nextJoints, solver_rule_version: 3 });
    setSaveMsg(`${confirmed ? 'Confirmed' : 'Unconfirmed'} joint group ${groupKey.replace('::', ' → ')}`);
  };

  const handleSaveLearnedRule = (earlierPart: string, laterPart: string) => {
    if (!result || !earlierPart || !laterPart || earlierPart === laterPart) return;
    const prev = result.settings.learned_rules ?? [];
    const seqRules = result.settings.sequence_constraints ?? [];
    const allRules = [...prev, ...seqRules];
    const exists = prev.some(
      (r) => r.kind === 'before' && r.a_part_or_unit === earlierPart && r.b_part_or_unit === laterPart
    );
    if (exists) return;
    const conflicts = allRules.some(
      (r) => r.kind === 'before' && r.a_part_or_unit === laterPart && r.b_part_or_unit === earlierPart
    );
    if (conflicts) {
      setSaveMsg(`Cannot save rule: conflicts with existing "${laterPart} before ${earlierPart}" rule.`);
      return;
    }
    updateSettings({
      learned_rules: [...prev, { kind: 'before', a_part_or_unit: earlierPart, b_part_or_unit: laterPart }],
    });
    setSaveMsg(`Saved learned rule: ${earlierPart} before ${laterPart}`);
  };

  const handleRemoveLearnedRule = (idx: number) => {
    if (!result) return;
    const prev = result.settings.learned_rules ?? [];
    updateSettings({ learned_rules: prev.filter((_, i) => i !== idx) });
  };

  const updateSettings = (patch: Partial<ProjectSettings>, recordUndo = true) => {
    if (!result) return;
    if (recordUndo) pushGlobalSnap();
    const nextSettings = { ...result.settings, ...patch };
    setResult({
      ...result,
      units: nextSettings.units,
      mounting_tree: null,
      state_hash: '',
      assembly_name: nextSettings.assembly_name_override || result.raw_assembly_name || result.assembly_name,
      settings: nextSettings,
    });
    if (patch.units) saveUserPreferences({ units: patch.units });
    if (patch.page_size) saveUserPreferences({ page_size: patch.page_size });
    if (patch.include_subassemblies !== undefined) {
      saveUserPreferences({ include_subassemblies: patch.include_subassemblies });
    }
    setDirty(true);
    setSaveMsg(null);
  };

  const makeStepPartForNode = (u: AssemblyNode, explicitLeafIds?: string[]): StepPart => {
    const existing = defaultPartByUnitId.get(u.id);
    const leafIds = explicitLeafIds ?? gatherLeafNodes(u).map((l) => l.id);
    if (existing && (!explicitLeafIds || explicitLeafIds.length === existing.leaf_ids.length)) {
      return { ...existing, leaf_ids: leafIds, suggested: false };
    }
    const c: [number, number, number] = u.bbox
      ? [
          0.5 * (u.bbox.min[0] + u.bbox.max[0]),
          0.5 * (u.bbox.min[1] + u.bbox.max[1]),
          0.5 * (u.bbox.min[2] + u.bbox.max[2]),
        ]
      : [0, 0, 0];
    return {
      unit_id: u.id,
      leaf_ids: leafIds,
      part_no: u.part_no || u.step_name,
      step_name: u.step_name,
      instance_path: u.instance_path ?? '',
      node_type: u.node_type,
      center: c,
      remove_dir: [0, 1, 0],
      explode_dist: Math.round(modelDiagMm * 0.25),
      collision_checked: false,
      collision_free: true,
      suggested: false,
    };
  };

  const addNodesToRecorded = (nodesToAdd: AssemblyNode[], targetStepIdx?: number, insertAt?: number) => {
    if (nodesToAdd.length === 0) return;
    const alreadyLeafIds = new Set(activeSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids)));
    const newParts: StepPart[] = [];
    const addedUnitIds: string[] = [];

    for (const u of nodesToAdd) {
      const candidateLeafNodes = gatherLeafNodes(u);
      const unseqNodes = candidateLeafNodes.filter((l) => !alreadyLeafIds.has(l.id));
      if (unseqNodes.length === 0) continue;
      if (unseqNodes.length === candidateLeafNodes.length) {
        // Strict 1:1 node mapping when whole subtree is unsequenced
        const unseqIds = unseqNodes.map((l) => l.id);
        unseqIds.forEach((lid) => alreadyLeafIds.add(lid));
        newParts.push(makeStepPartForNode(u, unseqIds));
        addedUnitIds.push(u.id);
      } else {
        // Partial sub-assembly slice: emit individual 1:1 leaf StepParts to prevent duplicate parent unit_ids & reload double-counting
        for (const lnode of unseqNodes) {
          alreadyLeafIds.add(lnode.id);
          newParts.push(makeStepPartForNode(lnode, [lnode.id]));
          addedUnitIds.push(lnode.id);
        }
      }
    }
    if (newParts.length === 0) return;

    const next = activeSteps.map((s) => ({ ...s, parts: [...s.parts] }));
    let sIdx = targetStepIdx ?? activeStepIdx ?? 0;
    if (next.length === 0) {
      next.push({
        step_number: 1,
        title: 'Step 1 - Base frame',
        notes: 'Assembly step 1.',
        bom: [],
        parts: [],
        source: 'manual',
      });
      sIdx = 0;
    }
    let clampedIdx = Math.max(0, Math.min(next.length - 1, sIdx));
    let insertPos = insertAt;
    if (next[clampedIdx]?.locked) {
      const nextUnlocked = next.findIndex((st, idx) => idx > clampedIdx && !st.locked);
      if (nextUnlocked >= 0) {
        clampedIdx = nextUnlocked;
      } else {
        const anyUnlocked = next.findIndex((st) => !st.locked);
        if (anyUnlocked >= 0) {
          clampedIdx = anyUnlocked;
        } else {
          next.push({
            step_number: next.length + 1,
            title: `Step ${next.length + 1}`,
            notes: `Assembly step ${next.length + 1}.`,
            bom: [],
            parts: [],
            source: 'manual',
          });
          clampedIdx = next.length - 1;
        }
      }
      insertPos = undefined;
    }
    if (insertPos !== undefined) {
      next[clampedIdx].parts.splice(insertPos, 0, ...newParts);
    } else {
      next[clampedIdx].parts.push(...newParts);
    }
    next[clampedIdx].source = 'manual';
    setActiveStepIdx(clampedIdx);
    setHighlightedLeafIds(new Set());
    setJustAddedUnitIds(new Set(addedUnitIds));
    setSelectedSeqUnitId(addedUnitIds[0]);
    pushRecordedSteps(next.map((s, idx) => ({ ...s, step_number: idx + 1 })));
    setSequenceSource('recorded');
  };

  const handleResetToAutoBaseline = async () => {
    if (!result) return;
    showConfirmModal({
      title: 'Reset to Auto Baseline?',
      scopeSummary: 'This will replace your recorded sequence with the auto-generated baseline.',
      consequences: [
        'Recorded sequence will be cleared',
        'Auto sequence will be restored as the active sequence',
        'Can be undone with Ctrl+Z',
        'Custom directions and manual insertions will be lost',
      ],
      confirmLabel: 'Reset to Auto',
      danger: true,
      onConfirm: async () => {
        if (!result) return;
        pushGlobalSnap();
        try {
          const res = await fetch(`/api/project/${result.file_hash}/auto-baseline`);
          if (res.ok) {
            const data = await res.json();
            const baselineSteps = Array.isArray(data.steps) ? data.steps : result.steps;
            setResult((prev) =>
              prev ? { ...prev, steps: baselineSteps, recorded_sequence: undefined } : prev
            );
          } else {
            setResult((prev) => (prev ? { ...prev, recorded_sequence: undefined } : prev));
          }
        } catch {
          setResult((prev) => (prev ? { ...prev, recorded_sequence: undefined } : prev));
        }
        setRecordedSteps([]);
        setSequenceSource('automatic');
        setActiveStepIdx(null);
        setJustAddedUnitIds(new Set());
        setHighlightedLeafIds(new Set());
        setAutoRecordWarnings([]);
        setSequenceDiagnostics([]);
        setStrategyScores([]);
        setSelectedStrategy(null);
        setRungSummary([]);
        setRawWarningsCount(0);
        setAcceptedManualCount(0);
        setDetectedJoints([]);
        setValidationNote(null);
        setDirty(true);
        setSaveMsg('Reset to auto baseline (Undo with Ctrl+Z)');
      },
    });
  };

  const jumpToWarningTarget = (stepNumber: number, partNo?: string, blockedByIds?: string[]) => {
    if (!result) return;
    const stepIdx = activeSteps.findIndex((s) => s.step_number === stepNumber);
    if (stepIdx < 0) return;
    const step = activeSteps[stepIdx];
    const targetPart =
      (partNo ? step.parts.find((p) => p.part_no === partNo) : undefined) ??
      step.parts.find((p) => p.collision_free === false && !p.manual_insertion) ??
      step.parts[0] ??
      null;
    setRecordMode(false);
    setBuildPlaybackMode(false);
    setBuildPlaying(false);
    setTab('steps');
    if (isCompactViewport) setStepsDrawerOpen(true);
    setActiveSub(null);
    setActiveStepIdx(stepIdx);
    if (targetPart) {
      const blockerLeaves: string[] = [];
      for (const bid of blockedByIds ?? []) {
        const bPart = activeSteps.flatMap((s) => s.parts).find((pp) => pp.unit_id === bid);
        if (bPart) blockerLeaves.push(...bPart.leaf_ids);
      }
      setHighlightedLeafIds(new Set([...targetPart.leaf_ids, ...blockerLeaves]));
      setSelectedId(targetPart.leaf_ids[0] ?? null);
      setFitSelectedSeq((s) => s + 1);
      setSelectedGizmoUnitId(targetPart.unit_id);
      setGizmoCollisionFree(null);
      setGizmoBlockingParts([]);
      runLivePathCheck(result.file_hash, activeSteps, stepIdx, targetPart.unit_id, targetPart.remove_dir);
    }
  };

  const handleGroupFastener = (partNo: string) => {
    if (!result) return;
    const cluster = hardwareClusters.find((item) => item.part_no === partNo);
    if (!cluster || cluster.count < 4) return;

    const clusterLeafIds = new Set(cluster.leaf_ids);
    const partsByUnitId = new Map<string, StepPart>();
    const addClusterParts = (steps: AssemblyStep[], overwrite: boolean) => {
      for (const step of steps) {
        for (const part of step.parts) {
          if (
            part.node_type !== 'part' ||
            part.part_no !== cluster.part_no ||
            !part.leaf_ids.every((id) => clusterLeafIds.has(id))
          ) {
            continue;
          }
          if (overwrite || !partsByUnitId.has(part.unit_id)) partsByUnitId.set(part.unit_id, part);
        }
      }
    };

    addClusterParts(result.steps, false);
    addClusterParts(recordedSteps, true);
    const groupedParts = Array.from(partsByUnitId.values());
    const coveredLeafIds = new Set(groupedParts.flatMap((part) => part.leaf_ids));
    if (groupedParts.length === 0 || cluster.leaf_ids.some((id) => !coveredLeafIds.has(id))) {
      setAutoRecordWarnings([
        `Could not safely group ${partNo}; every fastener must be a separate loose-part unit.`,
      ]);
      return;
    }

    const groupedUnitIds = new Set(groupedParts.map((part) => part.unit_id));
    const baseSteps = recordedSteps.length > 0 ? recordedSteps : result.steps;
    if (
      baseSteps.some(
        (step) => step.locked && step.parts.some((part) => groupedUnitIds.has(part.unit_id))
      )
    ) {
      setAutoRecordWarnings([`Unlock the existing ${partNo} step before grouping these fasteners.`]);
      return;
    }

    const firstOwnerIdx = baseSteps.findIndex((step) =>
      step.parts.some((part) => groupedUnitIds.has(part.unit_id))
    );
    if (
      firstOwnerIdx >= 0 &&
      baseSteps[firstOwnerIdx].parts
        .filter((part) => groupedUnitIds.has(part.unit_id)).length === groupedParts.length &&
      baseSteps.filter((step) => step.parts.some((part) => groupedUnitIds.has(part.unit_id))).length === 1
    ) {
      setAutoRecordWarnings([`${partNo} fasteners are already together in one step.`]);
      return;
    }

    const next = baseSteps
      .map((step) => ({
        ...step,
        parts: step.parts.filter((part) => !groupedUnitIds.has(part.unit_id)),
      }))
      .filter((step) => step.parts.length > 0);
    const firstOwner = Math.max(0, firstOwnerIdx);
    const insertAt =
      firstOwnerIdx < 0
        ? next.length
        : baseSteps
            .slice(0, firstOwner)
            .filter((step) => step.parts.some((part) => !groupedUnitIds.has(part.unit_id))).length;
    const totalVolume = cluster.leaf_ids.reduce(
      (volume, leafId) => volume + (nodeById.get(leafId)?.volume_mm3 ?? 0),
      0
    );
    next.splice(insertAt, 0, {
      step_number: insertAt + 1,
      title: `Install ${partNo} fasteners`,
      notes: `Grouped ${cluster.count} identical fasteners. Validate order before export.`,
      bom: [
        {
          part_no: partNo,
          qty: cluster.count,
          step_name: partNo,
          node_type: 'part',
          volume_mm3: totalVolume,
        },
      ],
      parts: groupedParts,
      source: 'manual',
    });

    pushRecordedSteps(next);
    setSequenceSource('recorded');
    setActiveStepIdx(insertAt);
    setValidationNote(null);
    setReachableNextUnitIds([]);
    setAutoRecordWarnings([`Grouped ${cluster.count} x ${partNo} into one step. Validate the order before export.`]);
  };

  const playbackSteps = activeSteps;

  const unsequencedWarningCount = useMemo(() => {
    if (!result || sequenceSource !== 'recorded' || recordedSteps.length === 0) return 0;
    const activeLeafIds = new Set(allLeaves.map((leaf) => leaf.id));
    const seqLeafIds = new Set(
      recordedSteps
        .flatMap((s) => s.parts.flatMap((p) => p.leaf_ids))
        .filter((leafId) => activeLeafIds.has(leafId))
    );
    return [...activeLeafIds].filter((leafId) => !seqLeafIds.has(leafId)).length;
  }, [result, sequenceSource, recordedSteps, allLeaves]);

  const { totalPlaybackParts, stepBoundaries } = useMemo(() => {
    const bounds: number[] = [];
    let acc = 0;
    for (const s of playbackSteps) {
      bounds.push(acc);
      acc += s.parts.length;
    }
    return { totalPlaybackParts: acc, stepBoundaries: bounds };
  }, [playbackSteps]);

  const simVerdictByUnitId = useMemo(() => {
    const map: Record<string, 'green' | 'amber' | 'red'> = {};
    if (!simReport) return map;
    for (const sr of simReport.steps) {
      for (const pr of sr.parts) map[pr.unit_id] = pr.verdict;
    }
    return map;
  }, [simReport]);

  const toolConeByUnitId = useMemo(() => {
    const map: Record<string, SimulationPathSegment> = {};
    if (!simReport) return map;
    for (const sr of simReport.steps) {
      for (const pr of sr.parts) {
        if (pr.tool_cone_segment) map[pr.unit_id] = pr.tool_cone_segment;
      }
    }
    return map;
  }, [simReport]);

  const flatSimParts = useMemo(
    () => (simReport ? simReport.steps.flatMap((sr) => sr.parts) : []),
    [simReport]
  );

  const maxBuildCursor = buildModeType === 'part' ? totalPlaybackParts : playbackSteps.length;

  useEffect(() => {
    if (!buildPlaybackMode || !buildPlaying || maxBuildCursor <= 0) return;
    let rafId = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      const dt = Math.max(0, Math.min(0.1, (now - lastTs) / 1000));
      lastTs = now;
      const prev = buildCursorRef.current;
      const next = prev + dt * buildSpeed * (buildModeType === 'part' ? 1.15 : 0.65);
      if (pauseOnViolation && simReport) {
        const prevSlot = Math.floor(prev);
        const nextSlot = Math.floor(next);
        if (nextSlot > prevSlot && lastPausedSlotRef.current !== prevSlot) {
          if (buildModeType === 'step') {
            const sr = simReport.steps[prevSlot];
            if (sr && (sr.verdict === 'red' || sr.verdict === 'amber')) {
              lastPausedSlotRef.current = prevSlot;
              const pausedPos = prevSlot + 0.99;
              buildCursorRef.current = pausedPos;
              setBuildCursor(pausedPos);
              setBuildPlaying(false);
              return;
            }
          } else {
            const pr = flatSimParts[prevSlot];
            if (pr && (pr.verdict === 'red' || pr.verdict === 'amber')) {
              lastPausedSlotRef.current = prevSlot;
              const pausedPos = prevSlot + 0.99;
              buildCursorRef.current = pausedPos;
              setBuildCursor(pausedPos);
              setBuildPlaying(false);
              return;
            }
          }
        }
      }
      if (next >= maxBuildCursor) {
        if (buildLoop) {
          lastPausedSlotRef.current = null;
          buildCursorRef.current = 0;
          setBuildCursor(0);
        } else {
          buildCursorRef.current = maxBuildCursor;
          setBuildCursor(maxBuildCursor);
          setBuildPlaying(false);
          return;
        }
      } else {
        buildCursorRef.current = next;
        setBuildCursor(next);
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [buildPlaybackMode, buildPlaying, buildSpeed, buildLoop, buildModeType, maxBuildCursor, pauseOnViolation, simReport, flatSimParts]);

  const buildPlaybackState: BuildPlaybackState = useMemo(
    () => ({
      enabled: buildPlaybackMode,
      mode: buildModeType,
      cursor: buildCursor,
      steps: playbackSteps,
      isPlaying: buildPlaying,
      showArrows: buildOverlays.arrows,
      showLabels: buildOverlays.labels,
      autoFrame: buildOverlays.autoFrame,
      colorByVerdict: colorByVerdict && !!simReport,
      simVerdictByUnitId,
      toolConeByUnitId,
    }),
    [
      buildPlaybackMode,
      buildModeType,
      buildCursor,
      playbackSteps,
      buildPlaying,
      buildOverlays,
      colorByVerdict,
      simReport,
      simVerdictByUnitId,
      toolConeByUnitId,
    ]
  );

  const playbackCounterInfo = useMemo(() => {
    if (!buildPlaybackMode || playbackSteps.length === 0) return null;
    if (buildModeType === 'step') {
      const sIdx = Math.max(0, Math.min(playbackSteps.length - 1, Math.floor(buildCursor || 0)));
      const st = playbackSteps[sIdx];
      if (!st) return null;
      const partNum = Math.min(totalPlaybackParts, (stepBoundaries[sIdx] ?? 0) + st.parts.length);
      return {
        stepIdx: sIdx,
        stepNum: sIdx + 1,
        totalSteps: playbackSteps.length,
        partNum: buildCursor >= playbackSteps.length ? totalPlaybackParts : partNum,
        totalParts: totalPlaybackParts,
        step: st,
      };
    }
    const pIdx = Math.max(0, Math.min(Math.max(0, totalPlaybackParts - 1), Math.floor(buildCursor || 0)));
    let sIdx = 0;
    for (let i = 0; i < stepBoundaries.length; i++) {
      if (pIdx >= stepBoundaries[i]) sIdx = i;
    }
    return {
      stepIdx: sIdx,
      stepNum: sIdx + 1,
      totalSteps: playbackSteps.length,
      partNum: buildCursor >= totalPlaybackParts ? totalPlaybackParts : pIdx + 1,
      totalParts: totalPlaybackParts,
      step: playbackSteps[sIdx],
    };
  }, [buildPlaybackMode, buildModeType, buildCursor, playbackSteps, stepBoundaries, totalPlaybackParts]);

  const recordViewState: RecordViewState = useMemo(() => {
    const seqLeaf = new Set<string>();
    const justLeaf = new Set<string>();
    for (const st of activeSteps) {
      for (const p of st.parts) {
        for (const lid of p.leaf_ids) {
          if (justAddedUnitIds.has(p.unit_id)) justLeaf.add(lid);
          else seqLeaf.add(lid);
        }
      }
    }
    return {
      enabled: recordMode,
      sequencedLeafIds: seqLeaf,
      justAddedLeafIds: justLeaf,
      highlightedLeafIds,
      hiddenLeafIds,
      isolatedLeafIds,
      showGhosts,
      xrayMode,
      onRecordClick: (leafId: string) => {
        if (!result) return;
        const leafNode = nodeById.get(leafId);
        if (!leafNode) return;
        const alreadyLeaf = new Set(activeSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids)));
        if (alreadyLeaf.has(leafId)) {
          handleLocatePart(leafId, false, '3d');
          return;
        }
        if (selectionLevel === 'subassembly') {
          const subOrLeaf = leafToSubOrUnit.get(leafId) ?? leafNode;
          addNodesToRecorded([subOrLeaf]);
        } else if (selectionLevel === 'identical') {
          const matches = allLeaves.filter((l) => {
            if (alreadyLeaf.has(l.id)) return false;
            if (matchIdenticalByGeometry && leafNode.mesh_id && l.mesh_id) {
              return l.mesh_id === leafNode.mesh_id;
            }
            return l.part_no === leafNode.part_no;
          });
          addNodesToRecorded(matches);
        } else {
          // Single individual leaf part
          addNodesToRecorded([leafNode]);
        }
      },
      onBoxSelectLeafIds: (leafIds: string[]) => {
        const picked: AssemblyNode[] = [];
        const seen = new Set<string>();
        for (const lid of leafIds) {
          const target = selectionLevel === 'subassembly' ? leafToSubOrUnit.get(lid) : nodeById.get(lid);
          if (target && !seen.has(target.id)) {
            seen.add(target.id);
            picked.push(target);
          }
        }
        addNodesToRecorded(picked);
      },
    };
  }, [
    recordMode,
    activeSteps,
    justAddedUnitIds,
    highlightedLeafIds,
    hiddenLeafIds,
    isolatedLeafIds,
    showGhosts,
    xrayMode,
    result,
    nodeById,
    leafToSubOrUnit,
    allLeaves,
    selectionLevel,
    matchIdenticalByGeometry,
    activeStepIdx,
  ]);

  const suppressedLeafSet = useMemo(
    () => new Set(result?.settings.suppressed_leaf_ids ?? []),
    [result?.settings.suppressed_leaf_ids]
  );

  const reachableLeafSet = useMemo(() => {
    const out = new Set<string>();
    for (const uid of reachableNextUnitIds) {
      const node = nodeById.get(uid);
      if (node) {
        for (const l of gatherLeafNodes(node)) out.add(l.id);
      }
    }
    return out;
  }, [reachableNextUnitIds, nodeById]);

  const inspectorSteps = activeSteps;
  const inspectorStepIdx = activeStepIdx;
  const inspectorStep = activeStep;

  const commitInspectorSteps = (nextSteps: AssemblyStep[], recordUndo = true) => {
    updateActiveSteps(nextSteps, recordUndo);
  };

  const stepOps = createStepListOps(activeSteps, activeStepIdx, setActiveStepIdx, updateActiveSteps, false, result?.tree);

  const togglePick3dMode = () => {
    setActivePanelSection('steps');
    setTab('steps');
    setBuildPlaybackMode(false);
    setBuildPlaying(false);
    setIsPlaying(false);
    setActiveSub(null);
    setRecordMode((picking) => {
      const next = !picking;
      if (next && activeStepIdx === null && activeSteps.length > 0) {
        setActiveStepIdx(0);
      }
      if (!next) setHighlightedLeafIds(new Set());
      return next;
    });
    if (isCompactViewport) setStepsDrawerOpen(true);
  };

  const activeGizmoSpec = useMemo(() => {
    if (!selectedGizmoUnitId || !inspectorStep || buildPlaybackMode || activeSub) return null;
    const sp = inspectorStep.parts.find((p) => p.unit_id === selectedGizmoUnitId);
    if (!sp) return null;
    return {
      unitId: sp.unit_id,
      center: sp.center,
      removeDir: sp.remove_dir,
      explodeDist: sp.explode_dist,
      collisionFree: gizmoCollisionFree ?? (sp.collision_checked ? sp.collision_free : null),
      blockingPartNos: gizmoBlockingParts,
    };
  }, [selectedGizmoUnitId, inspectorStep, buildPlaybackMode, activeSub, gizmoCollisionFree, gizmoBlockingParts]);

  const qaWarningCount = result
    ? result.checks.duplicates.filter((d) => !(result.settings.ignored_qa_keys ?? []).includes(`dup:${d.part_no}`)).length +
      ((result.settings.ignored_qa_keys ?? []).includes('unnamed') ? 0 : result.checks.unnamed_parts.length) +
      ((result.settings.ignored_qa_keys ?? []).includes('zero_vol') ? 0 : result.checks.zero_volume_parts.length) +
      ((result.settings.ignored_qa_keys ?? []).includes('no_contact') ? 0 : result.checks.no_contact_parts.length) +
      ((result.settings.ignored_qa_keys ?? []).includes('geometry_warnings') ? 0 : (result.checks.geometry_warnings ?? []).length) +
      ((result.settings.ignored_qa_keys ?? []).includes('transform_warnings') ? 0 : (result.checks.transform_warnings ?? []).length)
    : 0;

  const isJobActive = (candidate: JobStatus | null): candidate is JobStatus =>
    !!candidate &&
    candidate.status !== 'done' &&
    candidate.status !== 'error' &&
    candidate.status !== 'cancelled';
  const globalLoadingTasks: GlobalLoadingTask[] = [];
  if (isJobActive(job)) {
    globalLoadingTasks.push({
      id: `import-${job.job_id}`,
      label: 'Importing assembly',
      detail: job.stage,
      progress: job.progress,
      cancelJobId: job.job_id,
    });
  }
  if (isJobActive(autoRecordJob)) {
    globalLoadingTasks.push({
      id: `auto-record-${autoRecordJob.job_id}`,
      label: 'Auto-Recording sequence',
      detail: autoRecordJob.stage,
      progress: autoRecordJob.progress,
      cancelJobId: autoRecordJob.job_id,
    });
  }
  if (isJobActive(exportJob)) {
    globalLoadingTasks.push({
      id: `export-${exportJob.job_id}`,
      label: 'Exporting PDF',
      detail: exportJob.stage,
      progress: exportJob.progress,
      cancelJobId: exportJob.job_id,
    });
  }
  if (meshLoading) {
    globalLoadingTasks.push({
      id: 'viewer-meshes',
      label: 'Loading 3D model',
      detail: `${meshLoading.loaded} of ${meshLoading.total} meshes ready`,
      progress: (meshLoading.loaded / meshLoading.total) * 100,
    });
  }
  if (sheetPreviewLoading) {
    globalLoadingTasks.push({
      id: 'sheet-preview',
      label: 'Preparing sheet preview',
      detail: sheetPreviewLoading,
    });
  }
  if (revisionDiffLoading) {
    globalLoadingTasks.push({
      id: 'revision-diff',
      label: revisionDiffLoading,
    });
  }
  if (exportReadinessLoading) {
    globalLoadingTasks.push({
      id: 'export-readiness',
      label: 'Checking export readiness',
    });
  }
  if (validatingSeq) {
    globalLoadingTasks.push({ id: 'sequence-validation', label: 'Validating sequence' });
  }
  if (autoFixing) {
    globalLoadingTasks.push({
      id: autoFixJob ? `auto-fix-${autoFixJob.job_id}` : 'sequence-auto-fix',
      label: 'Auto-fixing sequence',
      detail: autoFixJob?.stage,
      progress: autoFixJob?.progress,
      cancelJobId: autoFixJob?.job_id,
    });
  }
  if (isJobActive(simJob)) {
    globalLoadingTasks.push({
      id: simJob.job_id ? `sim-${simJob.job_id}` : 'simulation',
      label: 'Running simulation',
      detail: simJob.stage,
      progress: simJob.progress,
      cancelJobId: simJob.job_id || undefined,
    });
  }

  const reviewIssueCount = sequenceDiagnostics.filter((issue) => issue.severity !== 'info').length;
  const setupJoints = detectedJoints.length > 0 ? detectedJoints : result?.settings.joints ?? [];
  const strategyConformance = result?.recorded_sequence?.provenance?.strategy_conformance;
  const strategyStatusLabel = strategyConformance
    ? {
        honored: 'Honored',
        repaired_not_honored: 'Repaired',
        modified: 'Modified',
        conflict: 'Conflict',
        legacy_unknown: 'Unknown',
      }[strategyConformance]
    : activeSteps.length > 0
      ? 'Automatic'
      : 'Not generated';
  const physicalStatusLabel = reviewIssueCount > 0
    ? `${reviewIssueCount} issue${reviewIssueCount === 1 ? '' : 's'}`
    : validationNote
      ? validationNote
      : 'Not checked';

  const cancelGlobalJob = async (jobId: string) => {
    if (simJob && simJob.job_id === jobId) {
      await handleCancelSimulation();
      return;
    }
    setAutoRecordJob((prev) => (prev && prev.job_id === jobId ? { ...prev, stage: 'Cancelling…' } : prev));
    setAutoFixJob((prev) => (prev && prev.job_id === jobId ? { ...prev, stage: 'Cancelling…' } : prev));
    try {
      const response = await fetch(`/api/jobs/${jobId}/cancel`, { method: 'POST' });
      if (!response.ok) throw new Error(`Cancel request failed (HTTP ${response.status}).`);
    } catch (error) {
      setImportError(error instanceof Error ? error.message : 'Could not cancel the background task.');
    }
  };

  const confirmBaseAndAxis = async (axis: UpAxisChoice) => {
    if (!result || !baseSuggestion?.unit_id) return;
    const unit = nodeById.get(baseSuggestion.unit_id);
    const rotated = axis !== result.settings.up_axis ? await handleQuickRotateUpAxis(axis) : null;
    const anchorPatch: Partial<ProjectSettings> = {
      anchor_unit_id: baseSuggestion.unit_id,
      anchor_instance_path: baseSuggestion.instance_path ?? unit?.instance_path ?? null,
      anchor_part_no: baseSuggestion.part_no ?? unit?.part_no ?? null,
      up_axis: axis,
    };
    if (rotated) {
      pushGlobalSnap();
      const nextSettings = { ...rotated.settings, ...anchorPatch };
      setResult({
        ...rotated,
        units: nextSettings.units,
        mounting_tree: null,
        state_hash: '',
        assembly_name: nextSettings.assembly_name_override || rotated.raw_assembly_name || rotated.assembly_name,
        settings: nextSettings,
      });
      setDirty(true);
    } else {
      updateSettings(anchorPatch);
    }
    if (unit && recordedSteps.length === 0) addNodesToRecorded([unit], 0);
    setSaveMsg(`Confirmed Base ${baseSuggestion.part_no || baseSuggestion.unit_id} & ${axis} up-axis`);
  };

  const confirmSuggestedBase = () => {
    if (!baseSuggestion?.unit_id) return;
    const unit = nodeById.get(baseSuggestion.unit_id);
    updateSettings({
      anchor_unit_id: baseSuggestion.unit_id,
      anchor_instance_path: baseSuggestion.instance_path ?? unit?.instance_path ?? null,
      anchor_part_no: baseSuggestion.part_no ?? unit?.part_no ?? null,
    });
    if (unit && recordedSteps.length === 0) addNodesToRecorded([unit], 0);
  };

  const downloadProjectExport = async (kind: 'bom' | 'pngs' | 'interactive-html' | 'bundle') => {
    if (!result) return;
    let exportStateHash = result.state_hash ?? '';
    if (dirty || !exportStateHash) {
      const saved = await saveProject();
      if (!saved) return;
      if (typeof saved === 'string' && saved.trim()) {
        exportStateHash = saved;
      }
    }
    if (!exportStateHash) {
      setApiError('Cannot export without a saved project state hash. Please save again.');
      return;
    }
    if (kind === 'interactive-html' || kind === 'bundle') {
      if (stageExportReadiness?.can_export === false) {
        setApiError('Export is blocked. Resolve the issues in Export options first.');
        setShowExportModal(true);
        return;
      }
      const hasWarnings =
        Boolean(stageExportReadiness) &&
        (stageExportReadiness!.unsequenced_leaf_ids.length > 0 ||
          stageExportReadiness!.collision_warning_steps.length > 0);
      if (hasWarnings) {
        setShowExportModal(true);
        return;
      }
      const variantParam = activeVariantId ? `&variant_id=${encodeURIComponent(activeVariantId)}` : '';
      const stateHashParam = `&state_hash=${encodeURIComponent(exportStateHash)}`;
      const targetUrl =
        kind === 'interactive-html'
          ? `/api/export/${result.file_hash}/interactive-html?sequence_source=${sequenceSource}${variantParam}&output_dir=output&warnings_acknowledged=false${stateHashParam}`
          : `/api/export/${result.file_hash}/bundle?warnings_acknowledged=false${stateHashParam}`;
      window.open(targetUrl, '_blank');
      return;
    }
    const stateHashParam = `&state_hash=${encodeURIComponent(exportStateHash)}`;
    const variantParam = activeVariantId ? `&variant_id=${encodeURIComponent(activeVariantId)}` : '';
    const url =
      kind === 'bom'
        ? `/api/export/${result.file_hash}/bom.xlsx?sequence_source=${sequenceSource}${variantParam}${stateHashParam}`
        : `/api/export/${result.file_hash}/pngs?sequence_source=${sequenceSource}&include_subassemblies=${result.settings.include_subassemblies}${
            result.settings.included_subassembly_ids
              ? `&included_subassembly_ids=${encodeURIComponent(result.settings.included_subassembly_ids.join(','))}`
              : ''
          }${stateHashParam}`;
    try {
      const res = await fetch(url);
      if (!res.ok) {
        const errPayload = await res.json().catch(() => null);
        setApiError(
          kind === 'bom'
            ? `Could not export parts list (HTTP ${res.status}).`
            : `Could not export page images (HTTP ${res.status}).`,
          errPayload
        );
        return;
      }
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objUrl;
      link.download =
        kind === 'bom' ? `${result.assembly_name}_BOM.xlsx` : `${result.assembly_name}_Sheets_PNG.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
    } catch (err) {
      setApiError(
        err instanceof Error ? err.message : 'Download failed. Check that the server is running.'
      );
    }
  };

  const exportCurrent3dPng = async () => {
    if (!result || (dirty && !(await saveProject()))) return;
    await downloadCanvasSnapshot(capturePngRef.current, `${result.assembly_name}_3D_View.png`);
  };

  const openExportModal = (mode: 'static' | '3d') => {
    setActivePanelSection('export');
    setExportInitialMode(mode);
    setShowExportModal(true);
  };

  const filteredRecentProjects = recentProjects.filter((project) => {
    const query = projectFilter.trim().toLowerCase();
    return (
      !query ||
      project.assembly_name.toLowerCase().includes(query) ||
      project.filename.toLowerCase().includes(query)
    );
  });

  return (
    <div
      className="h-screen w-screen flex flex-col overflow-hidden bg-slate-50 relative"
      onDragOver={(e) => {
        if (e.dataTransfer?.types?.includes('Files')) {
          e.preventDefault();
          setDragOverUpload(true);
        }
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragOverUpload(false);
      }}
      onDrop={(e) => {
        setDragOverUpload(false);
        const f = e.dataTransfer?.files?.[0];
        if (f) {
          e.preventDefault();
          uploadFile(f);
        }
      }}
    >
      <input
        ref={fileInputRef}
        type="file"
        accept=".step,.stp,.stepasm"
        onChange={handleUpload}
        className="hidden"
      />
      {dragOverUpload && (
        <div className="absolute inset-0 z-50 bg-[#0B2A4A]/70 border-4 border-dashed border-white flex items-center justify-center pointer-events-none">
          <div className="bg-white rounded-xl px-6 py-4 shadow-xl text-center">
            <div className="font-bold text-base text-[#0B2A4A]">Drop STEP (.step / .stp) File to Import</div>
            <div className="text-xs text-slate-600 mt-1">Cached hashes load instantly</div>
          </div>
        </div>
      )}
      <WorkbenchHeader
        result={result}
        activeStepCount={activeSteps.length}
        saveMsg={saveMsg}
        dirty={dirty}
        onReturnToProjects={() => {
          const returnToProjects = () => {
            setRecordMode(false);
            setBuildPlaybackMode(false);
            setBuildPlaying(false);
            setActiveStepIdx(null);
            setActiveSub(null);
            setSaveMsg(null);
            setResult(null);
            setDirty(false);
            setPendingDraft(null);
            refreshRecentProjects();
          };
          if (dirty) {
            showConfirmModal({
              title: 'Discard Unsaved Changes?',
              scopeSummary: 'Discard unsaved edits and return to Recent Projects?',
              consequences: [
                'All unsaved sequence edits will be lost',
                'Unsaved settings edits will be reverted',
              ],
              confirmLabel: 'Discard & Return',
              danger: true,
              onConfirm: returnToProjects,
              secondaryAction: {
                label: 'Save First',
                onClick: () => {
                  void saveProject();
                },
              },
              showSecondaryAction: true,
            });
            return;
          }
          returnToProjects();
        }}
        onSaveProject={() => void saveProject()}
        onOpenSettings={() => setShowSettings(true)}
        onResetToAutoBaseline={handleResetToAutoBaseline}
        onResetProject={resetProject}
        onOpenExportModal={() => openExportModal('static')}
      />

      {healthHints.length > 0 && (
        <div className="bg-amber-50 border-b border-amber-200 px-4 py-1.5 flex items-center justify-between gap-3 text-xs text-amber-900">
          <div className="flex items-center gap-2">
            <AlertTriangle size={14} className="shrink-0 text-amber-600" />
            <span>{healthHints.join(' • ')}</span>
          </div>
          <button
            onClick={() => setHealthHints([])}
            className="text-[11px] font-semibold px-2 py-0.5 rounded hover:bg-amber-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {importError && (
        <div className="bg-red-50 border-b border-red-200 px-4 py-1.5 flex items-center justify-between gap-3 text-xs text-red-900">
          <div className="flex items-center gap-2">
            <AlertTriangle size={14} className="shrink-0 text-red-600" />
            <span>{importError}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={copyErrorDetails}
              className="text-[11px] font-semibold px-2 py-0.5 rounded border border-red-300 bg-white hover:bg-red-100 flex items-center gap-1"
            >
              <Copy size={11} />
              Copy Error Details
            </button>
            <button
              onClick={copyDiagnostics}
              className="text-[11px] font-semibold px-2 py-0.5 rounded border border-red-300 bg-white hover:bg-red-100 flex items-center gap-1"
            >
              <Copy size={11} />
              Copy Diagnostics
            </button>
            <button
              onClick={() => {
                setImportError(null);
                setLastErrorTelemetry(null);
              }}
              className="text-[11px] font-semibold px-2 py-0.5 rounded hover:bg-red-100"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {result && pendingDraft && (
        <DraftRecoveryBanner
          pendingDraft={pendingDraft}
          activeSteps={activeSteps}
          onRestoreDraft={() => {
            const d = pendingDraft.draft;
            const recArr = d.recorded_steps ?? [];
            setResult((prev) =>
              prev
                ? {
                    ...prev,
                    steps: d.steps,
                    settings: d.settings,
                    build_variants:
                      d.build_variants && d.build_variants.length > 0
                        ? d.build_variants
                        : prev.build_variants,
                    active_variant_id:
                      d.active_variant_id !== undefined
                        ? d.active_variant_id
                        : prev.active_variant_id,
                    recorded_sequence:
                      recArr.length > 0
                        ? { steps: recArr, updated_at: d.saved_at }
                        : prev.recorded_sequence,
                  }
                : prev
            );
            if (d.active_variant_id !== undefined) {
              setActiveVariantId(d.active_variant_id ?? null);
            }
            setRecordedSteps(recArr);
            setSequenceSource(d.sequence_source);
            const parseSnapList = (arr: Array<Record<string, unknown>>): GlobalUndoEntry[] =>
              arr
                .map((u) => {
                  const rec = (u.recordedSteps as AssemblyStep[] | undefined) ?? [];
                  const autoS = (u.autoSteps as AssemblyStep[] | undefined) ?? d.steps;
                  const src = (u.sequenceSource as 'automatic' | 'recorded' | undefined) ?? d.sequence_source;
                  return {
                    sequenceSource: src,
                    autoSteps: autoS,
                    recordedSteps: rec,
                    settings: u.settings as ProjectSettings | undefined,
                    activeVariantId: u.activeVariantId as string | null | undefined,
                    buildVariants: u.buildVariants as ImportResult['build_variants'] | undefined,
                  };
                })
                .filter((x) => Array.isArray(x.recordedSteps) && Array.isArray(x.autoSteps));
            setUndoStack(parseSnapList(d.undo_stack ?? []));
            setRedoStack(parseSnapList(d.redo_stack ?? []));
            setDirty(true);
            setPendingDraft(null);
            setSaveMsg('Draft restored');
          }}
          onDiscardDraft={() => {
            fetch(`/api/project/${result.file_hash}/draft?purge_backups=true`, { method: 'DELETE' }).catch(() => {});
            setPendingDraft(null);
          }}
        />
      )}

      <div
        ref={workbenchRef}
        className={`flex-1 min-h-0 min-w-0 workbench-layout ${resizingWorkspace ? 'is-resizing' : ''}`}
        data-drawer-open={stepsDrawerOpen}
        style={{ '--steps-drawer-height': `${stepsDrawerHeight}px` } as React.CSSProperties}
      >
        {result && (
          <section
            className="steps-workspace-panel bg-white border-r border-slate-200 flex flex-col shrink-0"
            aria-label="Assembly workspace"
            data-testid="steps-workspace"
            style={isCompactViewport ? { height: stepsDrawerHeight } : { width: stepsPaneWidth }}
          >
            <div className="steps-workspace-heading">
              <div className="min-w-0 flex items-center gap-1.5">
                <span className="text-[11px] font-bold text-[#0B2A4A] truncate">
                  {WORKFLOW_STAGES.find((s) => s.id === activePanelSection)?.fullTitle ?? 'Workflow'}
                </span>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                {simBadge && (
                  <button
                    type="button"
                    data-testid="sim-state-badge"
                    onClick={() => {
                      setActivePanelSection('checks');
                      setShowSimPanel((visible) => !visible);
                      if (isCompactViewport) setStepsDrawerOpen(true);
                    }}
                    className={`workbench-sim-status shrink-0 ${simBadge.status}`}
                    title={simBadge.label}
                  >
                    {simBadge.status === 'passed_with_unchecked'
                      ? `Sim · ${simBadge.unchecked_items?.length ?? 0} unchecked`
                      : simBadge.status === 'not_simulated'
                      ? 'Not simulated'
                      : simBadge.status === 'passed'
                      ? 'Sim passed'
                      : simBadge.status === 'stale'
                      ? 'Sim stale'
                      : simBadge.label}
                  </button>
                )}
                <button
                  type="button"
                  className="steps-drawer-close"
                  aria-label="Close workflow panel"
                  title="Close workflow panel"
                  onClick={() => setStepsDrawerOpen(false)}
                >
                  <X size={15} />
                </button>
              </div>
            </div>

            {(() => {
              const activeStageIdx = Math.max(
                0,
                WORKFLOW_STAGES.findIndex((s) => s.id === activePanelSection)
              );
              const stageDots: Record<PanelSectionId, 'default' | 'complete' | 'attention'> = {
                prepare: !result.settings.anchor_unit_id || qaWarningCount > 0 ? 'attention' : 'complete',
                steps: recordMode ? 'attention' : activeSteps.length > 0 ? 'complete' : 'default',
                checks:
                  reviewIssueCount > 0 || simBadge?.status === 'failed'
                    ? 'attention'
                    : simBadge?.status === 'passed' || simBadge?.status === 'passed_with_unchecked'
                    ? 'complete'
                    : 'default',
                export: stageExportReadiness
                  ? stageExportReadiness.ready
                    ? 'complete'
                    : 'attention'
                  : 'default',
              };
              const prevStage = activeStageIdx > 0 ? WORKFLOW_STAGES[activeStageIdx - 1] : null;
              const nextStage =
                activeStageIdx < WORKFLOW_STAGES.length - 1 ? WORKFLOW_STAGES[activeStageIdx + 1] : null;
              return (
                <>
                  <nav className="workflow-stepper-bar" aria-label="Workflow stages">
                    <div
                      className="workflow-stepper-track"
                      style={{ '--stage-index': activeStageIdx } as React.CSSProperties}
                    >
                      <span className="workflow-stepper-thumb" aria-hidden="true" />
                      {WORKFLOW_STAGES.map((st) => {
                        const isCurrent = st.id === activePanelSection;
                        const dotTone = stageDots[st.id];
                        return (
                          <button
                            key={st.id}
                            type="button"
                            aria-current={isCurrent ? 'step' : undefined}
                            onClick={() => setActivePanelSection(st.id)}
                            className={`workflow-stepper-tab ${isCurrent ? 'is-active' : ''}`}
                            title={st.fullTitle}
                          >
                            <span className="flex items-center gap-1 min-w-0">
                              <span className="workflow-stepper-num">{st.num}</span>
                              <span className="truncate">{st.shortLabel}</span>
                              {dotTone !== 'default' && (
                                <span className={`workflow-stepper-dot ${dotTone}`} aria-hidden="true" />
                              )}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </nav>

                  <div className="workflow-stage-viewport">
                    <div
                      key={activePanelSection}
                      className={`workflow-stage-panel ${
                        stageSlideDir === 'forward' ? 'slide-forward' : 'slide-backward'
                      }`}
                    >
                      {activePanelSection === 'prepare' && (
                        <SetupStagePanel
                          result={result}
                          setupPanelTab={setupPanelTab}
                          onChangeTab={setSetupPanelTab}
                          baseSuggestion={baseSuggestion}
                          setupJoints={setupJoints}
                          allLeaves={allLeaves}
                          qaWarningCount={qaWarningCount}
                          activeSub={activeSub}
                          explodeFactor={explodeFactor}
                          hardwareClusters={hardwareClusters}
                          otherProjectsCount={recentProjects.filter((rp) => rp.file_hash !== result.file_hash).length}
                          onConfirmJointGroup={handleConfirmJointGroup}
                          onConfirmBaseAndAxis={confirmBaseAndAxis}
                          onConfirmSuggestedBase={confirmSuggestedBase}
                          onOpenBomMetaModal={() => setShowBomMetaModal(true)}
                          onOpenSettings={(section) => {
                            if (section) setSettingsSection(section);
                            setShowSettings(true);
                          }}
                          onOpenReviewStage={() => setActivePanelSection('checks')}
                          onOpenRevDiffModal={() => setShowRevDiffModal(true)}
                          onUpdateSettings={(patch) => updateSettings(patch)}
                          onFocusLeaf={(leafId) => {
                            setSelectedId(leafId);
                            setFitSelectedSeq((s) => s + 1);
                          }}
                          onSetSaveMsg={setSaveMsg}
                          onSelectSubassembly={(sub) => {
                            setActiveSub(sub);
                            if (sub) setActiveStepIdx(null);
                          }}
                          onExplodeChange={setExplodeFactor}
                          onSetSubCamera={(subKey) => {
                            const cam = captureCameraRef.current?.();
                            if (!cam) return;
                            updateSettings({
                              subassembly_cameras: { ...(result.settings.subassembly_cameras ?? {}), [subKey]: cam },
                            });
                            setSaveMsg('Sub-assembly camera saved');
                          }}
                          onClearSubCamera={(subKey) => {
                            const nextCams = { ...(result.settings.subassembly_cameras ?? {}) };
                            delete nextCams[subKey];
                            updateSettings({ subassembly_cameras: nextCams });
                          }}
                          onFlattenSub={async (subKey) => {
                            const nextFlat = Array.from(
                              new Set([...(result.settings.flattened_subassembly_ids ?? []), subKey])
                            );
                            const res = await fetch(`/api/project/${result.file_hash}/subassembly-structure`, {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({
                                custom_groups: result.settings.custom_subassembly_groups ?? [],
                                flattened_subassembly_ids: nextFlat,
                              }),
                            });
                            if (res.ok) {
                              const updated: ImportResult = await res.json();
                              setResult(updated);
                              setActiveSub(null);
                              setSaveMsg('Sub-assembly flattened');
                            }
                          }}
                          onGroupCluster={async (partNo, leafIds) => {
                            const nextGroups = [
                              ...(result.settings.custom_subassembly_groups ?? []),
                              { group_id: `grp_${Date.now().toString(36)}`, title: `${partNo}_GROUP`, leaf_ids: leafIds },
                            ];
                            const res = await fetch(`/api/project/${result.file_hash}/subassembly-structure`, {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({
                                custom_groups: nextGroups,
                                flattened_subassembly_ids: result.settings.flattened_subassembly_ids ?? [],
                              }),
                            });
                            if (res.ok) {
                              const updated: ImportResult = await res.json();
                              setResult(updated);
                              setSaveMsg(`Grouped ${partNo}`);
                            }
                          }}
                        />
                      )}

                      {activePanelSection === 'steps' && (
                        <SequenceStagePanel
                          result={result}
                          tab={tab}
                          onSelectTab={(nextTab) => selectWorkspaceTab(nextTab)}
                          recordMode={recordMode}
                          onTogglePickMode={togglePick3dMode}
                          activeSteps={activeSteps}
                          recordedSteps={recordedSteps}
                          sequenceSource={sequenceSource}
                          variantsList={variantsList}
                          activeVariant={activeVariant}
                          variantBadges={variantBadges}
                          dirty={dirty}
                          isExportRunning={isExportRunning}
                          allLeaves={allLeaves}
                          suppressedLeafSet={suppressedLeafSet}
                          activeStepIdx={activeStepIdx}
                          buildPlaybackMode={buildPlaybackMode}
                          playbackCounterInfo={playbackCounterInfo}
                          hoveredId={hoveredId}
                          selectedId={selectedId}
                          canUndo={undoStack.length > 0}
                          canRedo={redoStack.length > 0}
                          autoRecordJob={autoRecordJob}
                          autoRecordWarnings={autoRecordWarnings}
                          validationNote={validationNote}
                          sequenceDiagnostics={sequenceDiagnostics}
                          selectedStrategy={selectedStrategy}
                          strategyScores={strategyScores}
                          simBadge={simBadge}
                          hardwareClusters={hardwareClusters}
                          locateUnitId={locateUnitId}
                          locatedLeafIds={locatedLeafIds}
                          partThumbnails={partThumbnails}
                          leafMeshIdByLeafId={leafMeshIdByLeafId}
                          reachableNextCount={reachableNextUnitIds.length}
                          validatingSeq={validatingSeq}
                          autoFixing={autoFixing}
                          advancedMode={advancedMode}
                          onSelectVariant={(vid) => void handleSelectVariant(vid)}
                          onCreateVariant={(name, src) => void handleCreateVariant(name, src)}
                          onRenameVariant={(vid, name) => void handleRenameVariant(vid, name)}
                          onDeleteVariant={handleDeleteVariant}
                          onOpenCompareBuilds={() => setShowCompareBuildsModal(true)}
                          onUpgradeValidationRules={handleUpgradeValidationRules}
                          onUpdateSettings={(patch) => updateSettings(patch)}
                          onOpenBomRoles={() => setShowBomMetaModal(true)}
                          onOpenReviewStage={() => setActivePanelSection('checks')}
                          onUndo={performUndo}
                          onRedo={performRedo}
                          onStartNewStep={(insertAt) => {
                            const n = activeSteps.length + 1;
                            const newStep: AssemblyStep = {
                              step_number: n,
                              title: `Step ${n} - Assembly group`,
                              notes: `Assembly step ${n}.`,
                              bom: [],
                              parts: [],
                              source: 'manual',
                            };
                            const next = [...activeSteps];
                            const targetIdx =
                              insertAt !== undefined
                                ? Math.max(0, Math.min(insertAt, next.length))
                                : next.length;
                            next.splice(targetIdx, 0, newStep);
                            pushRecordedSteps(next.map((s, i) => ({ ...s, step_number: i + 1 })));
                            setSequenceSource('recorded');
                            setActiveStepIdx(targetIdx);
                          }}
                          onInsertNode={(node, stepIdx) => addNodesToRecorded([node], stepIdx)}
                          onAutoRecord={(mode, granularity, strat) =>
                            void handleAutoRecord(mode, granularity, undefined, undefined, strat)
                          }
                          onGroupFastener={handleGroupFastener}
                          onPreviewCluster={(leafIds) => {
                            if (!leafIds.length) return;
                            setHighlightedLeafIds(new Set(leafIds));
                            setSelectedId(leafIds[0]);
                            setFitSelectedSeq((s) => s + 1);
                          }}
                          onWatchPlayback={() => {
                            setRecordMode(false);
                            setBuildPlaybackMode(true);
                            setBuildCursor(0);
                            setBuildPlaying(true);
                          }}
                          onRequestClearSequence={() => {
                            showConfirmModal({
                              title: 'Clear Sequence?',
                              scopeSummary: 'This will clear all sequence steps.',
                              consequences: [
                                'All steps will be removed from the active build',
                                'Can be undone with Ctrl+Z',
                              ],
                              confirmLabel: 'Clear Sequence',
                              danger: true,
                              onConfirm: () => {
                                pushRecordedSteps([]);
                                setSequenceSource('recorded');
                                setActiveStepIdx(null);
                                setJustAddedUnitIds(new Set());
                                setHighlightedLeafIds(new Set());
                                setAutoRecordWarnings([]);
                                setSequenceDiagnostics([]);
                                setStrategyScores([]);
                                setSelectedStrategy(null);
                                setRungSummary([]);
                                setRawWarningsCount(0);
                                setAcceptedManualCount(0);
                                setValidationNote(null);
                              },
                            });
                          }}
                          onResetToAuto={handleResetToAutoBaseline}
                          onRerunSelectedSteps={(stepNums, stratOverride) => {
                            const topIds = new Set(result.tree.children.map((c) => c.id));
                            const usesLeaves = activeSteps.some((st) =>
                              st.parts.some((p) => p.node_type === 'part' && !topIds.has(p.unit_id))
                            );
                            void handleAutoRecord('selection', usesLeaves ? 'leaves' : 'units', stepNums, undefined, stratOverride);
                          }}
                          onSelectStep={(idx) => {
                            if (buildPlaybackMode) {
                              setBuildPlaying(false);
                              setBuildCursor(buildModeType === 'step' ? idx : stepBoundaries[idx] ?? 0);
                            } else {
                              setActiveSub(null);
                              setActiveStepIdx(idx);
                            }
                          }}
                          onHoverPart={setHoveredId}
                          onSelectPart={(id) => handleLocatePart(id, false, 'card')}
                          onFitSelected={handleFitSelected}
                          onMovePart={stepOps.movePart}
                          onReorderStep={stepOps.reorderStep}
                          onSplitStep={stepOps.splitStep}
                          onMergeNext={stepOps.mergeNext}
                          onToggleLock={stepOps.toggleLock}
                          onRemovePart={stepOps.removePart}
                          onSetSelectedId={setSelectedId}
                        />
                      )}

                      {activePanelSection === 'checks' && (
                        <ReviewStagePanel
                          activeStepsCount={activeSteps.length}
                          strategyStatusLabel={strategyStatusLabel}
                          physicalStatusLabel={physicalStatusLabel}
                          simBadge={simBadge}
                          simJob={simJob}
                          showSimPanel={showSimPanel}
                          validatingSeq={validatingSeq}
                          autoFixing={autoFixing}
                          reviewIssueCount={reviewIssueCount}
                          validationNote={validationNote}
                          actionWarnings={autoRecordWarnings}
                          diagnostics={sequenceDiagnostics}
                          rungSummary={rungSummary}
                          rawWarningsCount={rawWarningsCount}
                          acceptedManualCount={acceptedManualCount}
                          joints={detectedJoints.length > 0 ? detectedJoints : result.settings.joints ?? []}
                          learnedRules={result.settings.learned_rules ?? []}
                          forcedPrecedence={forcedPrecedence}
                          deadlockSccs={deadlockSccs}
                          advancedMode={advancedMode}
                          onRunValidation={() => void handleValidateSequence()}
                          onRunSimulation={() => handleRunSimulation()}
                          onToggleSimPanel={() => setShowSimPanel((v) => !v)}
                          onAutoFixSequence={() => void handleAutoFixSequence()}
                          onOpenStepsStage={() => {
                            setBuildPlaybackMode(false);
                            setActivePanelSection('steps');
                          }}
                          onAcceptManual={handleAcceptManualInsertion}
                          onJumpToDiagnostic={jumpToWarningTarget}
                          onIgnoreDiagnostic={handleIgnoreDiagnostic}
                          onRestoreIgnoredIssue={handleRestoreIgnoredIssue}
                          ignoredIssueKeys={result.settings.ignored_qa_keys ?? []}
                          onMoveDiagnosticPart={handleMoveDiagnosticPart}
                          onSetDiagnosticPartDir={handleSetDiagnosticPartDir}
                          availableStepNumbers={activeSteps.map((s) => s.step_number)}
                          onDismissWarnings={() => {
                            setAutoRecordWarnings([]);
                            setRungSummary([]);
                          }}
                          onConfirmJointGroup={handleConfirmJointGroup}
                          onSaveLearnedRule={handleSaveLearnedRule}
                          onRemoveLearnedRule={handleRemoveLearnedRule}
                        />
                      )}

                      {activePanelSection === 'export' && (
                        <ExportStagePanel
                          showSheetPreview={showSheetPreview}
                          stageExportReadiness={stageExportReadiness}
                          stageExportReadinessError={stageExportReadinessError}
                          stageExportReadinessLoading={stageExportReadinessLoading}
                          onToggleSheetPreview={() => setShowSheetPreview((v) => !v)}
                          onOpenExportModal={openExportModal}
                          onDownloadExport={(kind) => void downloadProjectExport(kind)}
                          onExport3dPng={() => void exportCurrent3dPng()}
                          onRetryReadiness={() => setStageExportReadinessRetryKey((key) => key + 1)}
                        />
                      )}
                    </div>
                  </div>

                  <div className="workflow-stage-footer">
                    <button
                      type="button"
                      disabled={!prevStage}
                      onClick={() => prevStage && setActivePanelSection(prevStage.id)}
                      className="workflow-nav-btn"
                    >
                      <ChevronLeft size={13} />
                      {prevStage ? prevStage.shortLabel : 'Back'}
                    </button>
                    <span className="text-[10px] font-semibold text-slate-400">
                      {activeStageIdx + 1} / {WORKFLOW_STAGES.length}
                    </span>
                    <button
                      type="button"
                      disabled={!nextStage}
                      onClick={() => nextStage && setActivePanelSection(nextStage.id)}
                      className="workflow-nav-btn primary"
                    >
                      {nextStage ? `Next: ${nextStage.shortLabel}` : 'Done'}
                      {nextStage && <ChevronRight size={13} />}
                    </button>
                  </div>
                </>
              );
            })()}
          </section>
        )}

        {result && (
          <div
            className="workbench-resizer"
            role="separator"
            aria-label="Resize Steps workspace"
            aria-orientation={isCompactViewport ? 'horizontal' : 'vertical'}
            aria-valuemin={isCompactViewport ? 260 : 280}
            aria-valuemax={isCompactViewport ? 440 : 460}
            aria-valuenow={isCompactViewport ? stepsDrawerHeight : stepsPaneWidth}
            aria-valuetext={`${isCompactViewport ? stepsDrawerHeight + ' pixels high' : stepsPaneWidth + ' pixels wide'}`}
            tabIndex={0}
            onPointerDown={(event) => {
              event.currentTarget.setPointerCapture(event.pointerId);
              setResizingWorkspace(true);
            }}
            onPointerMove={resizeWorkspace}
            onPointerUp={finishWorkspaceResize}
            onLostPointerCapture={finishWorkspaceResize}
            onDoubleClick={resetWorkspaceSize}
            onKeyDown={handleWorkspaceResizeKeyDown}
            title="Drag to resize; use arrow keys to adjust; double-click to reset"
            style={isCompactViewport ? { bottom: stepsDrawerHeight } : undefined}
          />
        )}

        <div className="workbench-main-shell flex-1 flex flex-col min-w-0">
          <div className="flex-1 flex min-h-0 min-w-0">
          <main className="flex-1 relative min-h-0 min-w-0">
            {result ? (
              <>
                <CadViewer
                  fileHash={result.file_hash}
                upAxis={result.settings.up_axis}
                tree={result.tree}
                glbFiles={result.glb_files}
                activeSubassembly={activeSub}
                activeStep={activeStep}
                previousLeafIds={previousLeafIds}
                prevMode={prevMode}
                explodeFactor={explodeFactor}
                pickExplodeFactor={pickExplodeFactor}
                hoveredId={hoveredId}
                selectedId={selectedId}
                hiddenLeafIds={hiddenLeafIds}
                isolatedLeafIds={isolatedLeafIds}
                suppressedLeafIds={suppressedLeafSet}
                reachableLeafIds={reachableLeafSet}
                fitSelectedSeq={fitSelectedSeq}
                gizmoSpec={activeGizmoSpec}
                onMeshLoadingChange={setMeshLoading}
                onGizmoChange={(uid, dir, _dist) => {
                  if (!inspectorStep || inspectorStepIdx === null || inspectorStep.locked) return;
                  if (gizmoCheckTimerRef.current) clearTimeout(gizmoCheckTimerRef.current);
                  gizmoCheckTimerRef.current = setTimeout(() => {
                    runLivePathCheck(result.file_hash, inspectorSteps, inspectorStepIdx, uid, dir);
                  }, 120);
                }}
                onGizmoCancel={() => {
                  if (gizmoCheckTimerRef.current) {
                    clearTimeout(gizmoCheckTimerRef.current);
                    gizmoCheckTimerRef.current = null;
                  }
                  livePathAbortRef.current?.abort();
                }}
                onGizmoCommit={(uid, dir, dist) => {
                  if (!inspectorStep || inspectorStepIdx === null || inspectorStep.locked) return;
                  if (gizmoCheckTimerRef.current) {
                    clearTimeout(gizmoCheckTimerRef.current);
                    gizmoCheckTimerRef.current = null;
                  }
                  const patched = inspectorStep.parts.map((p) =>
                    p.unit_id === uid
                      ? {
                          ...p,
                          remove_dir: dir,
                          explode_dist: dist,
                          explode_override: true,
                          collision_checked: false,
                          manual_insertion: false,
                          manual_fingerprint: null,
                        }
                      : p
                  );
                  const nextSteps = [...inspectorSteps];
                  nextSteps[inspectorStepIdx] = { ...inspectorStep, source: 'manual', parts: patched };
                  commitInspectorSteps(nextSteps, true);
                  runLivePathCheck(result.file_hash, nextSteps, inspectorStepIdx, uid, dir);
                }}
                onFitSelected={() => setFitSelectedSeq((s) => s + 1)}
                onDoubleClick={handleFitSelected}
                locateUnitId={locateUnitId}
                locatedLeafIds={locatedLeafIds}
                locateStepIdx={locateStepIdx}
                locateStepTitle={locateStepTitle}
                onGoToStep={(idx) => setActiveStepIdx(idx)}
                onHideLeaf={(id) => setHiddenLeafIds((prev) => new Set([...prev, id]))}
                onIsolateLeaf={(id) => setIsolatedLeafIds(new Set([id]))}
                onShowAllLeaves={() => {
                  setHiddenLeafIds(new Set());
                  setIsolatedLeafIds(null);
                }}
                onLocateInTree={(id) => {
                  setRecordMode(false);
                  setActivePanelSection('steps');
                  selectWorkspaceTab('tree');
                  handleLocatePart(id, false, 'card');
                }}
                onShowHelp={() => setShowHelpModal(true)}
                onThumbnailsReady={setPartThumbnails}
                onMeshesSettled={(settledHash) => {
                  if (thumbCapturedRef.current.has(settledHash)) return;
                  const png = capturePngRef.current?.();
                  if (!png) return;
                  thumbCapturedRef.current.add(settledHash);
                  fetch(`/api/projects/${settledHash}/thumb`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ data_url: png }),
                  })
                    .then(() => refreshRecentProjects())
                    .catch(() => {});
                }}
                onHover={setHoveredId}
                onSelect={(id) => {
                  handleLocatePart(id, false, '3d');
                }}
                recordState={recordViewState}
                playbackState={buildPlaybackState}
                onCaptureReady={(fn) => {
                  capturePngRef.current = fn;
                }}
                onCaptureCameraReady={(fn) => {
                  captureCameraRef.current = fn;
                }}
                hudTopLeft={
                  <HudTopLeft
                    recordMode={recordMode}
                    buildPlaybackMode={buildPlaybackMode}
                    activeSub={activeSub}
                    buildOverlays={buildOverlays}
                    playbackCounterInfo={playbackCounterInfo}
                    unsequencedWarningCount={unsequencedWarningCount}
                    hiddenLeafIds={hiddenLeafIds}
                    isolatedLeafIds={isolatedLeafIds}
                    onShowAll={() => {
                      setHiddenLeafIds(new Set());
                      setIsolatedLeafIds(null);
                      setHighlightedLeafIds(new Set());
                    }}
                    pick3dControls={{
                      activeStepNumber: activeStepIdx !== null ? activeStepIdx + 1 : 1,
                      selectionLevel,
                      matchIdenticalByGeometry,
                      showGhosts,
                      xrayMode,
                      hasSelection: Boolean(selectedId || selectedSeqUnitId),
                      pickExplodeFactor,
                      onChangePickExplode: setPickExplodeFactor,
                      onChangeSelectionLevel: setSelectionLevel,
                      onToggleMatchGeometry: () => setMatchIdenticalByGeometry((v) => !v),
                      onToggleGhosts: () => setShowGhosts((v) => !v),
                      onToggleXray: () => setXrayMode((v) => !v),
                      onHideSelected: () => hideUnitLeaves(selectedId ?? selectedSeqUnitId),
                      onIsolateSelected: () => isolateUnitLeaves(selectedId ?? selectedSeqUnitId),
                      onUnhideAll: unhideAllLeaves,
                      onStopPick: togglePick3dMode,
                    }}
                  />
                }
                hudTopCenter={
                  <HudTopCenter
                    recordMode={recordMode}
                    buildPlaybackMode={buildPlaybackMode}
                    activeStepIdx={activeStepIdx}
                    locateStepIdx={locateStepIdx}
                    locateStepTitle={locateStepTitle}
                    locatePartLabel={locatePartLabel}
                    onGoToLocatedStep={() => {
                      if (locateStepIdx !== null) {
                        setActivePanelSection('steps');
                        setTab('steps');
                        setActiveStepIdx(locateStepIdx);
                      }
                    }}
                    onClearLocate={handleClearLocate}
                    onSetEditMode={() => {
                      setActivePanelSection('steps');
                      selectWorkspaceTab('steps');
                      setRecordMode(false);
                      setBuildPlaybackMode(false);
                      setBuildPlaying(false);
                      setIsPlaying(false);
                      setActiveSub(null);
                      setHighlightedLeafIds(new Set());
                      if (isCompactViewport) setStepsDrawerOpen(true);
                    }}
                    onSetRecordMode={togglePick3dMode}
                    onSetPlaybackMode={() => {
                      setRecordMode(false);
                      setIsPlaying(false);
                      setActiveSub(null);
                      setActivePanelSection('steps');
                      setTab('steps');
                      setBuildPlaybackMode((playing) => {
                        const next = !playing;
                        if (next) {
                          setBuildCursor(0);
                          setBuildPlaying(false);
                        }
                        return next;
                      });
                      if (isCompactViewport) setStepsDrawerOpen(true);
                    }}
                  />
                }
              />
              {isCompactViewport && !stepsDrawerOpen && (
                <button
                  type="button"
                  data-testid="open-workflow-drawer"
                  onClick={() => setStepsDrawerOpen(true)}
                  className="absolute bottom-3 left-3 z-10 px-3 py-1.5 rounded-full bg-[#0B2A4A] hover:bg-[#133b66] text-white text-xs font-semibold shadow-md border border-white/20 cursor-pointer"
                >
                  Open Workflow Panel
                </button>
              )}
              </>
            ) : (
              <HomeView
                recentProjects={recentProjects}
                filteredRecentProjects={filteredRecentProjects}
                projectFilter={projectFilter}
                onFilterChange={setProjectFilter}
                onChooseFile={() => fileInputRef.current?.click()}
                onLoadSample={loadSample}
                onRefreshProjects={refreshRecentProjects}
                onOpenRecent={handleOpenRecent}
                onDeleteRecent={handleDeleteRecent}
              />
            )}
          </main>
          {result && !buildPlaybackMode && !activeSub && inspectorStep && inspectorStepIdx !== null && (
            <ActiveStepInspector
              docked
              step={inspectorStep}
              modelDiagMm={modelDiagMm}
              units={result.settings.units}
              defaultPartByUnitId={defaultPartByUnitId}
              selectedGizmoUnitId={selectedGizmoUnitId}
              gizmoCollisionFree={activeGizmoSpec?.collisionFree ?? gizmoCollisionFree}
              gizmoBlockingParts={gizmoBlockingParts}
              onSelectGizmoUnit={(uid) => {
                setSelectedGizmoUnitId(uid);
                setGizmoCollisionFree(null);
                setGizmoBlockingParts([]);
                if (uid && result && inspectorStep && inspectorStepIdx !== null) {
                  const part = inspectorStep.parts.find((pp) => pp.unit_id === uid);
                  if (part) {
                    runLivePathCheck(result.file_hash, inspectorSteps, inspectorStepIdx, uid, part.remove_dir);
                  }
                }
              }}
              onCaptureCamera={() => captureCameraRef.current?.() ?? null}
              onUpdateStep={(updated) => {
                const next = [...inspectorSteps];
                next[inspectorStepIdx] = updated;
                const now = Date.now();
                const prevMark = lastMetadataUndoRef.current;
                const sameStepRecent = Boolean(prevMark && prevMark.stepIdx === inspectorStepIdx && now - prevMark.at < 800);
                lastMetadataUndoRef.current = { stepIdx: inspectorStepIdx, at: now };
                commitInspectorSteps(next, !sameStepRecent);
              }}
              onApplyIdenticalAllSteps={(templates) => {
                let touched = 0;
                const next = inspectorSteps.map((st, idx) => {
                  if (st.locked && idx !== inspectorStepIdx) return st;
                  let stepChanged = false;
                  const patchedParts = st.parts.map((pt) => {
                    const tpl = templates[pt.part_no];
                    if (!tpl) return pt;
                    stepChanged = true;
                    touched += 1;
                    return {
                      ...pt,
                      remove_dir: tpl.remove_dir,
                      explode_dist: tpl.explode_dist,
                      explode_override: true,
                      collision_checked: false,
                    };
                  });
                  return stepChanged ? { ...st, source: 'manual' as const, parts: patchedParts } : st;
                });
                commitInspectorSteps(next, true);
                setSaveMsg(`Applied explode vectors to ${touched} identical part(s) across unlocked steps`);
              }}
              locateUnitId={locateUnitId}
              locatedLeafIds={locatedLeafIds}
              partThumbnails={partThumbnails}
              leafMeshIdByLeafId={leafMeshIdByLeafId}
              onSelectPart={(id) => handleLocatePart(id, false, 'card')}
            />
          )}
          {showSheetPreview && result && (
            <LiveSheetPreview
              fileHash={result.file_hash}
              glbFiles={result.glb_files}
              sequenceSource={sequenceSource}
              steps={result.steps}
              recordedSteps={recordedSteps}
              settings={result.settings}
              activeStepNumber={activeStep?.step_number ?? null}
              activeSubassemblyId={
                activeSub ? (activeSub.subassembly_id ?? activeSub.representative_id) : null
              }
              onLoadingChange={setSheetPreviewLoading}
              onFocusPartNo={(partNo) => {
                const matchPart = activeStep?.parts.find((p) => p.part_no === partNo);
                if (matchPart) {
                  setSelectedId(matchPart.leaf_ids[0] ?? null);
                  setFitSelectedSeq((s) => s + 1);
                  setSelectedGizmoUnitId(matchPart.unit_id);
                } else {
                  const leaf = allLeaves.find((l) => l.part_no === partNo);
                  if (leaf) {
                    setSelectedId(leaf.id);
                    setFitSelectedSeq((s) => s + 1);
                  }
                }
              }}
              onClose={() => setShowSheetPreview(false)}
            />
          )}
          </div>

          {result && showSimPanel && !isJobActive(simJob) && (simJob || simReport || simBadge) && (
            <SimulationDrawer
              simJob={simJob}
              simReport={simReport}
              simBadge={simBadge}
              colorByVerdict={colorByVerdict}
              pauseOnViolation={pauseOnViolation}
              showToleranceAmbers={showToleranceAmbers}
              onChangeColorByVerdict={setColorByVerdict}
              onChangePauseOnViolation={setPauseOnViolation}
              onChangeShowToleranceAmbers={setShowToleranceAmbers}
              onCancelSimulation={handleCancelSimulation}
              onJumpToPart={(sIdx, unitId) => {
                setRecordMode(false);
                setBuildPlaybackMode(true);
                setBuildModeType('step');
                setBuildPlaying(false);
                setBuildCursor(sIdx);
                setActiveStepIdx(sIdx);
                const sp = playbackSteps[sIdx]?.parts.find((p) => p.unit_id === unitId);
                if (sp) setHighlightedLeafIds(new Set(sp.leaf_ids));
              }}
              onClose={() => setShowSimPanel(false)}
            />
          )}

          {result && (
            <TimelineTransport
              steps={activeSteps}
              playbackMode={buildPlaybackMode}
              onChangePlaybackMode={(enabled) => {
                setRecordMode(false);
                setIsPlaying(false);
                setActiveSub(null);
                setBuildPlaybackMode(enabled);
                if (enabled) {
                  lastPausedSlotRef.current = null;
                  buildCursorRef.current = 0;
                  setBuildCursor(0);
                  setBuildPlaying(false);
                }
              }}
              activeStepIdx={activeStepIdx}
              isStepPlaying={isPlaying}
              explodeFactor={explodeFactor}
              prevMode={prevMode}
              onSelectStep={(idx) => {
                setActiveSub(null);
                setActiveStepIdx(idx);
              }}
              onToggleStepPlay={() => {
                setActiveSub(null);
                if (activeStepIdx === null) setActiveStepIdx(0);
                setIsPlaying((p) => !p);
              }}
              onExplodeChange={setExplodeFactor}
              onPrevModeChange={setPrevMode}
              buildModeType={buildModeType}
              cursor={buildCursor}
              maxCursor={maxBuildCursor}
              isBuildPlaying={buildPlaying}
              speed={buildSpeed}
              loop={buildLoop}
              overlays={buildOverlays}
              stepBoundaries={stepBoundaries}
              onChangeBuildModeType={(m) => {
                lastPausedSlotRef.current = null;
                setBuildModeType(m);
                buildCursorRef.current = 0;
                setBuildCursor(0);
                setBuildPlaying(false);
              }}
              onChangeCursor={(c) => {
                lastPausedSlotRef.current = null;
                setBuildPlaying(false);
                const clamped = Math.max(0, Math.min(maxBuildCursor, c));
                buildCursorRef.current = clamped;
                setBuildCursor(clamped);
              }}
              onToggleBuildPlay={() => {
                if (buildCursorRef.current >= maxBuildCursor) {
                  lastPausedSlotRef.current = null;
                  buildCursorRef.current = 0;
                  setBuildCursor(0);
                }
                setBuildPlaying((p) => !p);
              }}
              onPrevPart={() => {
                lastPausedSlotRef.current = null;
                setBuildPlaying(false);
                setBuildCursor((c) => {
                  const v = Math.max(0, Math.floor(c) - 1);
                  buildCursorRef.current = v;
                  return v;
                });
              }}
              onNextPart={() => {
                lastPausedSlotRef.current = null;
                setBuildPlaying(false);
                setBuildCursor((c) => {
                  const v = Math.min(maxBuildCursor, Math.floor(c) + 1);
                  buildCursorRef.current = v;
                  return v;
                });
              }}
              onPrevStep={() => {
                lastPausedSlotRef.current = null;
                setBuildPlaying(false);
                if (buildModeType === 'step') {
                  setBuildCursor((c) => {
                    const v = Math.max(0, Math.floor(c) - 1);
                    buildCursorRef.current = v;
                    return v;
                  });
                } else {
                  const curIdx = playbackCounterInfo?.stepIdx ?? 0;
                  const v = stepBoundaries[Math.max(0, curIdx - 1)] ?? 0;
                  buildCursorRef.current = v;
                  setBuildCursor(v);
                }
              }}
              onNextStep={() => {
                lastPausedSlotRef.current = null;
                setBuildPlaying(false);
                if (buildModeType === 'step') {
                  setBuildCursor((c) => {
                    const v = Math.min(maxBuildCursor, Math.floor(c) + 1);
                    buildCursorRef.current = v;
                    return v;
                  });
                } else {
                  const curIdx = playbackCounterInfo?.stepIdx ?? 0;
                  const v = curIdx + 1 < stepBoundaries.length ? stepBoundaries[curIdx + 1] : maxBuildCursor;
                  buildCursorRef.current = v;
                  setBuildCursor(v);
                }
              }}
              onChangeSpeed={setBuildSpeed}
              onToggleLoop={() => setBuildLoop((l) => !l)}
              onToggleOverlay={(k) => setBuildOverlays((o) => ({ ...o, [k]: !o[k] }))}
            />
          )}
        </div>
      </div>

      {showExportModal && result && (
        <ExportPdfModal
          result={result}
      initialMode={exportInitialMode}
          activeStep={activeStep}
          activeSequenceSource={sequenceSource}
          recordedSteps={recordedSteps}
          buildVariants={result.build_variants}
          activeVariantId={activeVariantId}
          dirty={dirty}
          onUpdateSettings={updateSettings}
          onBeforeExport={saveProject}
          onCapturePng={() => (capturePngRef.current ? capturePngRef.current() : null)}
          onJumpToStep={jumpToWarningTarget}
          onJobChange={setExportJob}
          onReadinessLoadingChange={setExportReadinessLoading}
          onClose={() => setShowExportModal(false)}
        />
      )}

      {showCompareBuildsModal && result && (result.build_variants?.length ?? 0) >= 2 && (
        <CompareBuildsModal
          fileHash={result.file_hash}
          variants={result.build_variants ?? []}
          activeVariantId={activeVariantId}
          onActivateVariant={(vid) => void handleSelectVariant(vid)}
          onLocatePart={(uid) => handleLocatePart(uid, true, 'search')}
          onClose={() => setShowCompareBuildsModal(false)}
        />
      )}

      {showRevDiffModal && result && (
        <RevisionDiffModal
          targetHash={result.file_hash}
          targetAssemblyName={result.assembly_name}
          recentProjects={recentProjects}
          onLoadingChange={setRevisionDiffLoading}
          onApplied={(hydrated, { autoPlaceNew, summary }) => {
            applyImportedResult(hydrated);
            setShowRevDiffModal(false);
            setSaveMsg(summary);
            if (autoPlaceNew) {
              setRecordMode(true);
              void handleAutoRecord('remaining', 'units', undefined, hydrated);
            }
          }}
          onClose={() => setShowRevDiffModal(false)}
        />
      )}

      {confirmModal && (
        <ConfirmActionModal
          isOpen={confirmModal.isOpen}
          onClose={() => setConfirmModal(null)}
          onConfirm={confirmModal.onConfirm}
          title={confirmModal.title}
          scopeSummary={confirmModal.scopeSummary}
          consequences={confirmModal.consequences}
          confirmLabel={confirmModal.confirmLabel}
          danger={confirmModal.danger}
          secondaryAction={confirmModal.secondaryAction}
          showSecondaryAction={confirmModal.showSecondaryAction}
        />
      )}

      {showSettings && result && (
        <ProjectSettingsModal
          result={result}
          settingsSection={settingsSection}
          dirty={dirty}
          onChangeSection={setSettingsSection}
          onUpdateSettings={(patch) => updateSettings(patch)}
          onRotateUpAxis={(nextAxis) => void handleQuickRotateUpAxis(nextAxis)}
          onRecomputeDirections={() => void handleRecomputeDirections()}
          onOpenBomMetaModal={() => setShowBomMetaModal(true)}
          onSetImportError={setImportError}
          onCopyDiagnostics={() => void copyDiagnostics()}
          onSaveProject={saveProject}
          onClose={() => setShowSettings(false)}
        />
      )}

      {showBomMetaModal && result && (
        <BomMetaModal
          result={result}
          dirty={dirty}
          onUpdateSettings={(patch) => updateSettings(patch)}
          onSaveProject={saveProject}
          onSetSaveMsg={setSaveMsg}
          onClose={() => setShowBomMetaModal(false)}
        />
      )}

      {showHelpModal && <ShortcutsModal onClose={() => setShowHelpModal(false)} />}

      {trashToast && (
        <div
          role="status"
          className="fixed bottom-4 right-4 z-50 bg-[#0B2A4A] text-white px-3.5 py-2.5 rounded-lg shadow-lg border border-white/15 flex items-center gap-3 text-xs"
        >
          <span>
            Moved <strong>{trashToast.assemblyName}</strong> to trash.
          </span>
          <button
            type="button"
            onClick={() => void restoreTrashedProject(trashToast.fileHash)}
            className="px-2.5 py-1 rounded bg-emerald-500 hover:bg-emerald-400 text-white font-semibold text-[11px]"
          >
            Undo
          </button>
          <button
            type="button"
            onClick={() => setTrashToast(null)}
            aria-label="Dismiss trash notification"
            className="text-slate-300 hover:text-white p-0.5"
          >
            <X size={14} />
          </button>
        </div>
      )}

      <GlobalLoadingIndicator tasks={globalLoadingTasks} onCancelJob={(jobId) => void cancelGlobalJob(jobId)} />
    </div>
  );
}

export default App;


