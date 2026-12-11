import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Upload,
  Layers,
  FolderTree,
  ListOrdered,
  AlertTriangle,
  FileDown,
  FileSpreadsheet,
  ImageDown,
  Save,
  RotateCcw,
  Settings,
  ChevronDown,
  ChevronRight,
  FolderClock,
  Trash2,
  Copy,
  X,
  Search,
  Box,
  Eye,
  EyeOff,
  GitCompare,
  ShieldCheck,
} from 'lucide-react';
import { CadViewer, BuildPlaybackState, RecordViewState } from './components/CadViewer';
import { AssemblyTree } from './components/AssemblyTree';
import { SubassemblyPanel } from './components/SubassemblyPanel';
import { StepTimeline } from './components/StepTimeline';
import { ActiveStepInspector, SequenceTriagePanel, StepListEditor } from './components/StepEditorPanel';
import { ExportPdfModal } from './components/ExportPdfModal';
import { GlobalLoadingIndicator } from './components/GlobalLoadingIndicator';
import type { GlobalLoadingTask } from './components/GlobalLoadingIndicator';
import { LiveSheetPreview } from './components/LiveSheetPreview';
import { RevisionDiffModal } from './components/RevisionDiffModal';
import { ConfirmActionModal } from './components/ConfirmActionModal';
import { CompareBuildsModal } from './components/CompareBuildsModal';
import { BaseAxisBanner } from './components/recording/BaseAxisBanner';
import {
  AutoRecordGranularity,
  BaseSuggestion,
  RecordSequencePanel,
  SelectionLevel,
} from './components/RecordSequencePanel';
import { BuildPlaybackBar, PlaybackOverlays } from './components/BuildPlaybackBar';
import type {
  AssemblyNode,
  AssemblyStep,
  BuildVariant,
  CategoryProfileChoice,
  ExportLanguage,
  ExportReadinessReport,
  HealthInfo,
  ImportResult,
  JobStatus,
  JointSpec,
  PartMeta,
  ProjectDraft,
  ProjectSettings,
  ProjectSummary,
  SequenceConstraint,
  PrecedenceDAG,
  SequenceDiagnosticIssue,
  SequenceStrategyChoice,
  SimulationBadge,
  SimulationPathSegment,
  SimulationReport,
  StepCamera,
  StepPart,
  StrategyScore,
  SubassemblySpec,
  UnitChoice,
  UpAxisChoice,
} from './types';
import { loadUserPreferences, saveUserPreferences } from './utils/preferences';
import { useAutoRecord } from './hooks/useAutoRecord';
import { useProjectLifecycle } from './hooks/useProjectLifecycle';
import { useSimulation } from './hooks/useSimulation';
import { GlobalUndoEntry, useVariantEditor } from './hooks/useVariantEditor';
import { useViewportSelection } from './hooks/useViewportSelection';

function gatherLeafNodes(node: AssemblyNode): AssemblyNode[] {
  if (node.node_type === 'part') return [node];
  return node.children.flatMap(gatherLeafNodes);
}

export function App() {
  const [job, setJob] = useState<JobStatus | null>(null);
  const [exportJob, setExportJob] = useState<JobStatus | null>(null);
  const [meshLoading, setMeshLoading] = useState<{ loaded: number; total: number } | null>(null);
  const [sheetPreviewLoading, setSheetPreviewLoading] = useState<string | null>(null);
  const [revisionDiffLoading, setRevisionDiffLoading] = useState<string | null>(null);
  const [exportReadinessLoading, setExportReadinessLoading] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [tab, setTab] = useState<'steps' | 'subs' | 'tree'>('steps');
  const [workflowStage, setWorkflowStage] = useState<'setup' | 'sequence' | 'review' | 'export'>('setup');
  const [exportInitialMode, setExportInitialMode] = useState<'static' | '3d'>('static');
  const [stageExportReadiness, setStageExportReadiness] = useState<ExportReadinessReport | null>(null);
  const [stageExportReadinessError, setStageExportReadinessError] = useState<string | null>(null);
  const [stageExportReadinessLoading, setStageExportReadinessLoading] = useState(false);
  const [stageExportReadinessRetryKey, setStageExportReadinessRetryKey] = useState(0);
  const [setupPanelTab, setSetupPanelTab] = useState<'overview' | 'parts' | 'joints'>('overview');
  const [settingsSection, setSettingsSection] = useState<'document' | 'assembly' | 'sequence' | 'advanced'>('document');
  const [stepsPaneWidth, setStepsPaneWidth] = useState(() => {
    const width = loadUserPreferences().steps_pane_width ?? 360;
    return Math.max(280, Math.min(460, width));
  });
  const [stepsDrawerHeight, setStepsDrawerHeight] = useState(() => {
    const height = loadUserPreferences().steps_drawer_height ?? 300;
    return Math.max(260, Math.min(440, height));
  });
  const [stepsDrawerOpen, setStepsDrawerOpen] = useState(false);
  const [viewportWidth, setViewportWidth] = useState(() => window.innerWidth);
  const [resizingWorkspace, setResizingWorkspace] = useState(false);
  const [activeSub, setActiveSub] = useState<SubassemblySpec | null>(null);
  const [activeStepIdx, setActiveStepIdx] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [prevMode, setPrevMode] = useState<'grey' | 'transparent'>('grey');
  const [explodeFactor, setExplodeFactor] = useState(1.0);
  const [pendingUpAxisFrom, setPendingUpAxisFrom] = useState<UpAxisChoice | null>(null);
  const [projectFilter, setProjectFilter] = useState('');
  const [showSettings, setShowSettings] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);
  const [healthHints, setHealthHints] = useState<string[]>([]);
  const [healthData, setHealthData] = useState<HealthInfo | null>(null);
  const [advancedMode, setAdvancedMode] = useState<boolean>(() => Boolean(loadUserPreferences().advanced_mode));
  const [showAllChecks, setShowAllChecks] = useState(false);
  const [dragOverUpload, setDragOverUpload] = useState(false);
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [showBomMetaModal, setShowBomMetaModal] = useState(false);
  const [bomPreviewData, setBomPreviewData] = useState<{
    matched: Array<{ csv_part_no: string; matched_part_no: string; role?: string | null }>;
    unmatched: Array<{ part_no: string; reason: string }>;
    proposed_role_overrides: Record<string, 'base' | 'upright' | 'deck' | 'inner' | 'panel' | 'door' | 'fastener'>;
    proposed_part_metadata: Record<string, PartMeta>;
  } | null>(null);
  const [showSheetPreview, setShowSheetPreview] = useState(false);
  const [showRevDiffModal, setShowRevDiffModal] = useState(false);
  const [showCompareBuildsModal, setShowCompareBuildsModal] = useState(false);
  const [variantDialog, setVariantDialog] = useState<{
    mode: 'create' | 'rename';
    name: string;
    sourceMode: 'duplicate' | 'baseline' | 'empty';
  } | null>(null);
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
  const [unnamedRenameId, setUnnamedRenameId] = useState<string | null>(null);
  const [unnamedRenameText, setUnnamedRenameText] = useState('');
  const [validatingSeq, setValidatingSeq] = useState(false);
  const [autoFixing, setAutoFixing] = useState(false);
  const [validatedSequenceFingerprint, setValidatedSequenceFingerprint] = useState<string | null>(null);
  const [reachableNextUnitIds, setReachableNextUnitIds] = useState<string[]>([]);
  const [selectedGizmoUnitId, setSelectedGizmoUnitId] = useState<string | null>(null);
  const [gizmoCollisionFree, setGizmoCollisionFree] = useState<boolean | null>(null);
  const [gizmoBlockingParts, setGizmoBlockingParts] = useState<string[]>([]);
  const [hardwareClusters, setHardwareClusters] = useState<
    Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>
  >([]);
  const [constraintKind, setConstraintKind] = useState<SequenceConstraint['kind']>('before');
  const [constraintA, setConstraintA] = useState('');
  const [constraintB, setConstraintB] = useState('');
  const [constraintMembers, setConstraintMembers] = useState<string[]>([]);
  const [carryoverSourceHash, setCarryoverSourceHash] = useState<string>('');
  const fileInputRef = useRef<HTMLInputElement>(null);
  const workbenchRef = useRef<HTMLDivElement>(null);
  const thumbCapturedRef = useRef<Set<string>>(new Set());
  const captureCameraRef = useRef<(() => StepCamera | null) | null>(null);
  const gizmoCheckTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const uploadTokenRef = useRef(0);

  useEffect(() => {
    const updateViewportWidth = () => setViewportWidth(window.innerWidth);
    window.addEventListener('resize', updateViewportWidth);
    return () => window.removeEventListener('resize', updateViewportWidth);
  }, []);

  const selectWorkspaceTab = (nextTab: 'steps' | 'subs' | 'tree') => {
    setTab(nextTab);
    setWorkflowStage('sequence');
    if (viewportWidth < 1100) setStepsDrawerOpen(true);
  };

  const isCompactViewport = viewportWidth < 1100;

  const resizeWorkspace = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!resizingWorkspace || !workbenchRef.current) return;
    const bounds = workbenchRef.current.getBoundingClientRect();
    if (isCompactViewport) {
      setStepsDrawerHeight(Math.max(260, Math.min(440, bounds.bottom - event.clientY)));
    } else {
      setStepsPaneWidth(Math.max(280, Math.min(460, event.clientX - bounds.left)));
    }
  };

  const finishWorkspaceResize = () => {
    setResizingWorkspace(false);
    saveUserPreferences({
      steps_pane_width: stepsPaneWidth,
      steps_drawer_height: stepsDrawerHeight,
    });
  };

  const handleWorkspaceResizeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const amount = event.shiftKey ? 32 : 16;
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    if (isCompactViewport) {
      const next = event.key === 'Home'
        ? 260
        : event.key === 'End'
          ? 440
          : stepsDrawerHeight + (event.key === 'ArrowUp' ? amount : event.key === 'ArrowDown' ? -amount : 0);
      const height = Math.max(260, Math.min(440, next));
      setStepsDrawerHeight(height);
      saveUserPreferences({ steps_drawer_height: height });
    } else {
      const next = event.key === 'Home'
        ? 280
        : event.key === 'End'
          ? 460
          : stepsPaneWidth + (event.key === 'ArrowRight' ? amount : event.key === 'ArrowLeft' ? -amount : 0);
      const width = Math.max(280, Math.min(460, next));
      setStepsPaneWidth(width);
      saveUserPreferences({ steps_pane_width: width });
    }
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
    modelDiagMm,
  } = useMemo(() => {
    const leaves: AssemblyNode[] = [];
    const byId = new Map<string, AssemblyNode>();
    const l2sub = new Map<string, AssemblyNode>();
    const dp = new Map<string, StepPart>();
    if (!result) {
      return {
        allLeaves: leaves,
        nodeById: byId,
        leafToSubOrUnit: l2sub,
        defaultPartByUnitId: dp,
        modelDiagMm: 1000,
      };
    }
    const walkTree = (node: AssemblyNode, nearestSub: AssemblyNode | null) => {
      byId.set(node.id, node);
      const nextSub = node.node_type === 'subassembly' ? node : nearestSub;
      if (node.node_type === 'part') {
        leaves.push(node);
        l2sub.set(node.id, nextSub ?? node);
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

  // C1: Click-to-sequence recording state
  const [recordMode, setRecordMode] = useState(false);
  const [recStepIdx, setRecStepIdx] = useState(0);
  const [baseSuggestion, setBaseSuggestion] = useState<BaseSuggestion | null>(null);

  // C2: Build-from-scratch playback state
  const [buildPlaybackMode, setBuildPlaybackMode] = useState(false);
  const [buildModeType, setBuildModeType] = useState<'part' | 'step'>('part');
  const [buildCursor, setBuildCursor] = useState(0);
  const [buildPlaying, setBuildPlaying] = useState(false);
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
    if (sequenceSource === 'recorded' && recordedSteps.length > 0) return recordedSteps;
    return result.steps;
  }, [result, sequenceSource, recordedSteps]);

  useEffect(() => {
    if (!result || workflowStage !== 'export') return;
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
  }, [result, workflowStage, sequenceSource, activeVariantId, activeSteps, stageExportReadinessRetryKey]);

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
      { sequenceSource, autoSteps: result.steps, recordedSteps, settings: result.settings },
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
    precedenceDag,
    setPrecedenceDag,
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
    setWorkflowStage('setup');
    setSetupPanelTab('overview');
    setTab('steps');
    setStepsDrawerOpen(false);
    setRecordMode(false);
    setBuildPlaybackMode(false);
    setActiveSub(null);
    setDirty(false);
    setPendingUpAxisFrom(null);
    setConstraintKind('before');
    setConstraintA('');
    setConstraintB('');
    setConstraintMembers([]);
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
    setRecStepIdx(0);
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
    setValidatedSequenceFingerprint(null);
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
    const res = await fetch(`/api/projects/${fileHash}/open`, { method: 'POST' });
    if (!res.ok) {
      setImportError('Failed to open cached project.');
      return;
    }
    const data: ImportResult = await res.json();
    applyImportedResult(data);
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

  const resetSequenceOnly = async () => {
    if (!result) return;
    showConfirmModal({
      title: 'Reset Sequence Only?',
      scopeSummary: 'This will clear the recorded sequence while preserving all project settings and metadata.',
      consequences: [
        'Recorded sequence steps will be cleared',
        'Role overrides, joints, learned rules, and BOM metadata stay intact',
        'Active view will switch back to the auto-inferred baseline',
      ],
      confirmLabel: 'Reset Sequence',
      danger: true,
      onConfirm: async () => {
        if (!result) return;
        const res = await fetch(`/api/project/${result.file_hash}/reset-sequence`, { method: 'POST' });
        if (res.ok) {
          const updated: ImportResult = await res.json();
          setResult(updated);
          setRecordedSteps([]);
          setSequenceSource('automatic');
          setActiveStepIdx(null);
          setRecStepIdx(0);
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
          setDirty(false);
          setSaveMsg('Sequence reset (settings preserved)');
        } else {
          const payload = await res.json().catch(() => null);
          setApiError('Failed to reset sequence', payload);
        }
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
  };

  const handleQuickRotateUpAxis = async (nextAxis: UpAxisChoice) => {
    if (!result) return;
    const prevAxis = result.settings.up_axis;
    if (nextAxis === prevAxis) return;
    try {
      const recPayload =
        recordedSteps.length > 0 || result.recorded_sequence
          ? {
              steps: recordedSteps.map((s, i) => ({ ...s, step_number: i + 1 })),
              base_unit_id: recordedSteps[0]?.parts[0]?.unit_id ?? null,
              base_instance_path: recordedSteps[0]?.parts[0]?.instance_path ?? null,
              updated_at: new Date().toISOString(),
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
        return;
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
    };
    setRedoStack((r) => [...r.slice(-29), curSnap]);
    setUndoStack((u) => u.slice(0, -1));
    setSequenceSource(prevSnap.sequenceSource);
    const nextSettings = prevSnap.settings ?? result.settings;
    setResult({
      ...result,
      steps: prevSnap.autoSteps,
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
    };
    setUndoStack((u) => [...u.slice(-29), curSnap]);
    setRedoStack((r) => r.slice(0, -1));
    setSequenceSource(nxtSnap.sequenceSource);
    const nextSettings = nxtSnap.settings ?? result.settings;
    setResult({
      ...result,
      steps: nxtSnap.autoSteps,
      settings: nextSettings,
      units: nextSettings.units,
      assembly_name: nextSettings.assembly_name_override || result.raw_assembly_name || result.assembly_name,
    });
    setRecordedSteps(nxtSnap.recordedSteps);
    setDirty(true);
    setSaveMsg(null);
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setHighlightedLeafIds(new Set());
        setSelectedId(null);
        setSelectedSeqUnitId(null);
        setShowHelpModal(false);
        return;
      }
      const target = e.target as HTMLElement | null;
      const typing =
        !!target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);
      if (typing) return;

      if (e.key === '?') {
        e.preventDefault();
        setShowHelpModal((v) => !v);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey) {
        if (undoStack.length > 0) {
          e.preventDefault();
          performUndo();
        }
        return;
      }
      if (
        ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') ||
        ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'z')
      ) {
        if (redoStack.length > 0) {
          e.preventDefault();
          performRedo();
        }
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || !result) return;

      const k = e.key.toLowerCase();
      if (k === 'f') {
        e.preventDefault();
        setFitSelectedSeq((s) => s + 1);
      } else if (k === 'h' && selectedId) {
        e.preventDefault();
        setHiddenLeafIds((prev) => new Set([...prev, selectedId]));
      } else if (k === 'i' && selectedId) {
        e.preventDefault();
        setIsolatedLeafIds(new Set([selectedId]));
      } else if (k === 'u') {
        e.preventDefault();
        setHiddenLeafIds(new Set());
        setIsolatedLeafIds(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [result, selectedId, undoStack, redoStack, recordedSteps, sequenceSource]);

  // Debounced autosave draft with persistent global Undo/Redo ring buffer
  useEffect(() => {
    if (!result || !dirty || pendingDraft) return;
    const targetHash = result.file_hash;
    const timer = setTimeout(() => {
      const draftBody: ProjectDraft = {
        draft_schema_version: 1,
        file_hash: targetHash,
        saved_at: new Date().toISOString(),
        base_project_updated_at: null,
        sequence_source: sequenceSource,
        steps: result.steps,
        recorded_steps: recordedSteps,
        settings: result.settings,
        undo_stack: undoStack.slice(-30).map((s) => ({ ...s })),
        redo_stack: redoStack.slice(-30).map((s) => ({ ...s })),
      };
      fetch(`/api/project/${targetHash}/draft`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(draftBody),
      }).catch(() => {});
    }, 2500);
    return () => clearTimeout(timer);
  }, [result, dirty, pendingDraft, sequenceSource, recordedSteps, undoStack, redoStack]);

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

  const activeStepsFingerprint = useMemo(() => JSON.stringify(activeSteps), [activeSteps]);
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
      setResult(hydratedRes);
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
      setRecStepIdx(0);
    };
    if (!dirty) {
      const res = await fetch(`/api/project/${result.file_hash}/variants/${encodeURIComponent(nextVid)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ set_active: true }),
      });
      if (res.ok) {
        const data = await res.json();
        applyVariantLocally(data.result as ImportResult);
        void refreshVariants(result.file_hash);
        const badgeRes = await fetch(
          `/api/project/${result.file_hash}/simulation-badge?variant_id=${encodeURIComponent(nextVid)}`
        );
        if (badgeRes.ok) setSimBadge(await badgeRes.json());
        return;
      }
    }
    applyVariantLocally({ ...result, active_variant_id: nextVid });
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
    setResult((current) => current ? { ...current, mounting_tree: null, state_hash: '' } : current);
    if (sequenceSource === 'recorded' && recordedSteps.length > 0) {
      pushRecordedSteps(renumbered);
    } else {
      if (recordUndo) pushGlobalSnap();
      setResult({ ...result, steps: renumbered });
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
    })
      .then((r) => r.json())
      .then((d) => {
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
    if (fitCamera) setFitSelectedSeq((s) => s + 1);
  };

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
    setValidatedSequenceFingerprint(null);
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
          prev && prev.recorded_sequence
            ? {
                ...prev,
                recorded_sequence: {
                  ...prev.recorded_sequence,
                  provenance: data.provenance,
                },
              }
            : prev
        );
      }
      setValidatedSequenceFingerprint(JSON.stringify(normalizedSteps));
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
      setPrecedenceDag(data.precedence_dag ?? null);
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
    setAutoFixing(true);
    try {
      const res = await fetch(`/api/project/${result.file_hash}/auto-fix`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ steps: activeSteps, settings: result.settings }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err?.detail || `Auto-Fix failed (HTTP ${res.status}).`);
      }
      const data = await res.json();
      const normalizedSteps = (data.steps ?? []).map((step: AssemblyStep, index: number) => ({
        ...step,
        step_number: index + 1,
      }));
      updateActiveSteps(normalizedSteps);
      if (data.provenance) {
        setResult((prev) =>
          prev && prev.recorded_sequence
            ? {
                ...prev,
                recorded_sequence: {
                  ...prev.recorded_sequence,
                  provenance: data.provenance,
                },
              }
            : prev
        );
      }
      setValidatedSequenceFingerprint(JSON.stringify(normalizedSteps));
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
      setPrecedenceDag(data.precedence_dag ?? null);
      const fixedDirs = Number(data.fixed_directions ?? 0);
      const movedParts = Number(data.reordered_parts ?? 0);
      const unres = Number(data.unresolved_count ?? diags.filter((d) => d.severity !== 'info').length);
      setValidationNote(
        `Auto-Fix: updated ${fixedDirs} vector(s), reordered ${movedParts} part(s) — ${unres} unresolved root issue(s).`
      );
      setSaveMsg(`Auto-Fix complete (${unres} root issue(s) remaining)`);
    } catch (error) {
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
    const alreadyLeafIds = new Set(recordedSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids)));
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

    const next = recordedSteps.map((s) => ({ ...s, parts: [...s.parts] }));
    const sIdx = targetStepIdx ?? recStepIdx;
    if (next.length === 0) {
      next.push({
        step_number: 1,
        title: 'Step 1 - Base frame',
        notes: 'Recorded sequence step 1.',
        bom: [],
        parts: [],
        source: 'manual',
      });
      setRecStepIdx(0);
    }
    const clampedIdx = Math.max(0, Math.min(next.length - 1, sIdx));
    if (insertAt !== undefined) {
      next[clampedIdx].parts.splice(insertAt, 0, ...newParts);
    } else {
      next[clampedIdx].parts.push(...newParts);
    }
    next[clampedIdx].source = 'manual';
    setHighlightedLeafIds(new Set());
    setJustAddedUnitIds(new Set(addedUnitIds));
    setSelectedSeqUnitId(addedUnitIds[0]);
    pushRecordedSteps(next);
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
        setRecStepIdx(0);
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
    if (viewportWidth < 1100) setStepsDrawerOpen(true);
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
    setRecStepIdx(insertAt);
    setValidationNote(null);
    setValidatedSequenceFingerprint(null);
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

  const maxBuildCursor = buildModeType === 'part' ? totalPlaybackParts : playbackSteps.length;

  useEffect(() => {
    if (!buildPlaybackMode || !buildPlaying || maxBuildCursor <= 0) return;
    let rafId = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - lastTs) / 1000);
      lastTs = now;
      setBuildCursor((prev) => {
        const next = prev + dt * buildSpeed * (buildModeType === 'part' ? 1.15 : 0.65);
        if (pauseOnViolation && simReport) {
          const prevSlot = Math.floor(prev);
          const nextSlot = Math.floor(next);
          if (nextSlot > prevSlot) {
            if (buildModeType === 'step') {
              const sr = simReport.steps[prevSlot];
              if (sr && (sr.verdict === 'red' || sr.verdict === 'amber')) {
                setBuildPlaying(false);
                return prevSlot + 0.99;
              }
            } else {
              const flatParts = simReport.steps.flatMap((sr) => sr.parts);
              const pr = flatParts[prevSlot];
              if (pr && (pr.verdict === 'red' || pr.verdict === 'amber')) {
                setBuildPlaying(false);
                return prevSlot + 0.99;
              }
            }
          }
        }
        if (next >= maxBuildCursor) {
          if (buildLoop) return 0;
          setBuildPlaying(false);
          return maxBuildCursor;
        }
        return next;
      });
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [buildPlaybackMode, buildPlaying, buildSpeed, buildLoop, buildModeType, maxBuildCursor, pauseOnViolation, simReport]);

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
      const sIdx = Math.min(playbackSteps.length - 1, Math.floor(buildCursor));
      const st = playbackSteps[sIdx];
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
    const pIdx = Math.min(totalPlaybackParts - 1, Math.floor(buildCursor));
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
    for (const st of recordedSteps) {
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
        const alreadyLeaf = new Set(recordedSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids)));
        if (alreadyLeaf.has(leafId)) {
          const ownerPart = recordedSteps.flatMap((s) => s.parts).find((p) => p.leaf_ids.includes(leafId));
          if (ownerPart) {
            setSelectedSeqUnitId(ownerPart.unit_id);
            setHighlightedLeafIds(new Set(ownerPart.leaf_ids));
          }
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
    recordedSteps,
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
    recStepIdx,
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

  const activeGizmoSpec = useMemo(() => {
    if (!selectedGizmoUnitId || !activeStep || recordMode || buildPlaybackMode || activeSub) return null;
    const sp = activeStep.parts.find((p) => p.unit_id === selectedGizmoUnitId);
    if (!sp) return null;
    return {
      unitId: sp.unit_id,
      center: sp.center,
      removeDir: sp.remove_dir,
      explodeDist: sp.explode_dist,
      collisionFree: gizmoCollisionFree ?? (sp.collision_checked ? sp.collision_free : null),
      blockingPartNos: gizmoBlockingParts,
    };
  }, [selectedGizmoUnitId, activeStep, recordMode, buildPlaybackMode, activeSub, gizmoCollisionFree, gizmoBlockingParts]);

  const qaWarningCount = result
    ? result.checks.duplicates.filter((d) => !(result.settings.ignored_qa_keys ?? []).includes(`dup:${d.part_no}`)).length +
      ((result.settings.ignored_qa_keys ?? []).includes('unnamed') ? 0 : result.checks.unnamed_parts.length) +
      ((result.settings.ignored_qa_keys ?? []).includes('zero_vol') ? 0 : result.checks.zero_volume_parts.length) +
      ((result.settings.ignored_qa_keys ?? []).includes('no_contact') ? 0 : result.checks.no_contact_parts.length)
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
    globalLoadingTasks.push({ id: 'sequence-auto-fix', label: 'Auto-fixing sequence' });
  }

  const reviewIssueCount = sequenceDiagnostics.filter((issue) => issue.severity !== 'info').length;
  const setupJoints = detectedJoints.length > 0 ? detectedJoints : result?.settings.joints ?? [];
  const sequenceReviewed =
    activeSteps.length > 0 &&
    reviewIssueCount === 0 &&
    (simBadge?.status === 'passed' ||
      simBadge?.status === 'passed_with_unchecked' ||
      validationNote !== null);
  const nextActionLabel = isJobActive(job)
    ? 'Importing assembly'
    : isJobActive(autoRecordJob)
      ? 'Generating sequence'
      : isJobActive(exportJob)
        ? 'Preparing export'
        : validatingSeq
          ? 'Validating sequence'
          : autoFixing
            ? 'Repairing sequence'
        : result && !result.settings.anchor_unit_id
          ? 'Confirm the base and up-axis'
          : activeSteps.length === 0
            ? 'Create a sequence'
            : reviewIssueCount > 0
              ? `Review ${reviewIssueCount} issue${reviewIssueCount === 1 ? '' : 's'}`
              : validationNote === null
                ? 'Run sequence validation'
                : simBadge?.status === 'stale' || simBadge?.status === 'not_simulated'
                  ? 'Run simulation'
                  : 'Preview and export';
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
  const stageItems: Array<{ id: 'setup' | 'sequence' | 'review' | 'export'; label: string; detail: string; complete?: boolean; attention?: boolean }> = [
    {
      id: 'setup',
      label: 'Setup',
      detail: result?.settings.anchor_unit_id ? 'Confirmed' : 'Needs setup',
      complete: !!result?.settings.anchor_unit_id,
      attention: !!result && !result.settings.anchor_unit_id,
    },
    {
      id: 'sequence',
      label: 'Sequence',
      detail: activeSteps.length ? `${activeSteps.length} steps` : 'Not started',
      complete: activeSteps.length > 0,
    },
    {
      id: 'review',
      label: 'Review',
      detail: reviewIssueCount ? `${reviewIssueCount} issues` : sequenceReviewed ? 'Reviewed' : 'Run checks',
      complete: sequenceReviewed,
      attention: reviewIssueCount > 0,
    },
    { id: 'export', label: 'Export', detail: 'PDF · 3D · BOM' },
  ];

  const cancelGlobalJob = async (jobId: string) => {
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
    if (axis !== result.settings.up_axis) await handleQuickRotateUpAxis(axis);
    updateSettings({
      anchor_unit_id: baseSuggestion.unit_id,
      anchor_instance_path: baseSuggestion.instance_path ?? unit?.instance_path ?? null,
      anchor_part_no: baseSuggestion.part_no ?? unit?.part_no ?? null,
      up_axis: axis,
    });
    if (unit && recordedSteps.length === 0) addNodesToRecorded([unit], 0);
    setSaveMsg(`Confirmed Base ${baseSuggestion.part_no || baseSuggestion.unit_id} & ${axis} up-axis`);
  };

  const confirmSuggestedBase = () => {
    if (!baseSuggestion?.unit_id) return;
    const unit = nodeById.get(baseSuggestion.unit_id);
    if (unit) addNodesToRecorded([unit], 0);
  };

  const downloadProjectExport = async (kind: 'bom' | 'pngs') => {
    if (!result || (dirty && !(await saveProject()))) return;
    const url =
      kind === 'bom'
        ? `/api/export/${result.file_hash}/bom.xlsx?state_hash=${encodeURIComponent(result.state_hash ?? '')}`
        : `/api/export/${result.file_hash}/pngs?sequence_source=${sequenceSource}&include_subassemblies=${result.settings.include_subassemblies}${
            result.settings.included_subassembly_ids
              ? `&included_subassembly_ids=${encodeURIComponent(result.settings.included_subassembly_ids.join(','))}`
              : ''
          }&state_hash=${encodeURIComponent(result.state_hash ?? '')}`;
    const link = document.createElement('a');
    link.href = url;
    link.download =
      kind === 'bom' ? `${result.assembly_name}_BOM.xlsx` : `${result.assembly_name}_Sheets_PNG.zip`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const openExportModal = (mode: 'static' | '3d') => {
    setWorkflowStage('export');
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
      <header className="app-header min-h-12 bg-[#0B2A4A] text-white px-3 py-1 flex flex-nowrap items-center justify-between gap-2 shrink-0 shadow-sm">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="w-6 h-6 rounded-md bg-white/15 flex items-center justify-center">
              <Box size={14} className="text-sky-300" />
            </div>
            <span className="font-bold text-sm tracking-wide">STEP-to-Assembly</span>
          </div>
          {result && (
            <span className="text-xs px-2.5 py-0.5 rounded-full bg-white/10 border border-white/15 text-slate-100 truncate max-w-xs">
              {result.assembly_name} • {result.total_instances} parts • {activeSteps.length} steps
            </span>
          )}
          {saveMsg && (
            <span className="text-[11px] px-2.5 py-0.5 rounded-full bg-emerald-500 text-white font-semibold shadow-sm shrink-0">
              {saveMsg}
            </span>
          )}
        </div>
        <div className="app-header-actions flex items-center gap-1.5 flex-nowrap min-w-0">
          {result && (
            <>
              <button
                type="button"
                onClick={() => {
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
                        icon: <Save size={14} />,
                      },
                      showSecondaryAction: true,
                    });
                    return;
                  }
                  returnToProjects();
                }}
                className="px-2.5 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                title="Recent Projects"
              >
                <FolderClock size={13} />
                Projects
              </button>
              <button
                onClick={saveProject}
                className={`px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                  dirty ? 'bg-emerald-600 hover:bg-emerald-500 text-white' : 'bg-white/10 hover:bg-white/20'
                }`}
              >
                <Save size={13} />
                {dirty ? 'Save Edits*' : 'Save'}
              </button>
              <details className="app-header-menu">
                <summary aria-label="More project actions">
                  More <ChevronDown size={12} />
                </summary>
                <div className="app-header-menu-panel">
                  <button
                    type="button"
                    data-testid="workbench-mode-toggle"
                    onClick={() => {
                      const next = !advancedMode;
                      setAdvancedMode(next);
                      saveUserPreferences({ advanced_mode: next });
                    }}
                    title="Toggle Simple vs. Advanced workbench controls"
                  >
                    {advancedMode ? 'Use Simple controls' : 'Use Advanced controls'}
                  </button>
                  <button
                    type="button"
                    data-testid="reset-sequence-btn"
                    onClick={resetSequenceOnly}
                    title="Reset recorded sequence only (preserves settings & role overrides)"
                  >
                    <RotateCcw size={14} /> Reset sequence
                  </button>
                  <button
                    type="button"
                    data-testid="reset-project-btn"
                    onClick={resetProject}
                    className="danger"
                    title="Reset full project (deletes project.json & custom settings)"
                  >
                    Reset project
                  </button>
                  <button type="button" onClick={() => setShowSettings(true)} title="Project settings">
                    <Settings size={14} /> Project settings
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowSheetPreview((v) => !v)}
                    aria-pressed={showSheetPreview}
                    title="Toggle live 2D PDF sheet preview beside 3D viewport"
                  >
                    <Eye size={14} /> {showSheetPreview ? 'Hide sheet preview' : 'Sheet preview'}
                  </button>
                  {recentProjects.filter((rp) => rp.file_hash !== result.file_hash).length > 0 && (
                    <button
                      type="button"
                      onClick={() => setShowRevDiffModal(true)}
                      title="Compare and carry over sequence from another revision"
                    >
                      <GitCompare size={14} /> Compare revisions
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={async () => {
                      if (dirty && !(await saveProject())) return;
                      const idsParam = result.settings.included_subassembly_ids
                        ? `&included_subassembly_ids=${encodeURIComponent(result.settings.included_subassembly_ids.join(','))}`
                        : '';
                      const a = document.createElement('a');
                      a.href = `/api/export/${result.file_hash}/pngs?sequence_source=${sequenceSource}&include_subassemblies=${result.settings.include_subassemblies}${idsParam}&state_hash=${encodeURIComponent(result.state_hash ?? '')}`;
                      a.download = `${result.assembly_name}_Sheets_PNG.zip`;
                      document.body.appendChild(a);
                      a.click();
                      a.remove();
                    }}
                    title="Export step PNG snapshots"
                  >
                    <ImageDown size={14} /> Export PNGs
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      if (dirty && !(await saveProject())) return;
                      const a = document.createElement('a');
                      a.href = `/api/export/${result.file_hash}/bom.xlsx?state_hash=${encodeURIComponent(result.state_hash ?? '')}`;
                      a.download = `${result.assembly_name}_BOM.xlsx`;
                      document.body.appendChild(a);
                      a.click();
                      a.remove();
                    }}
                    title="Download Excel BOM"
                  >
                    <FileSpreadsheet size={14} /> Export BOM
                  </button>
                </div>
              </details>
              <button
                onClick={() => openExportModal('static')}
                className="px-2.5 py-1.5 rounded-md bg-[#E4572E] hover:bg-[#cc4a23] text-xs font-semibold flex items-center gap-1 cursor-pointer shadow-sm transition-colors"
              >
                <FileDown size={13} />
                Export PDF
              </button>
            </>
          )}
        </div>
      </header>

      {result && (
        <div className="workbench-stage-strip shrink-0">
          <nav aria-label="Assembly workflow stages" className="workbench-stage-nav">
            {stageItems.map((stage, index) => {
              const isActive = workflowStage === stage.id;
              return (
                <button
                  key={stage.id}
                  type="button"
                  data-testid={`stage-${stage.id}`}
                  aria-current={isActive ? 'step' : undefined}
                  onClick={() => {
                    setWorkflowStage(stage.id);
                    if (stage.id === 'sequence' || stage.id === 'review') {
                      setTab('steps');
                    }
                    if (viewportWidth < 1100) setStepsDrawerOpen(true);
                  }}
                  className={`workbench-stage-button ${isActive ? 'active' : ''} ${
                    stage.attention ? 'attention' : ''
                  }`}
                >
                  <span className="workbench-stage-number">{stage.complete ? '✓' : index + 1}</span>
                  <span className="min-w-0 text-left">
                    <span className="workbench-stage-label">{stage.label}</span>
                    <span className="workbench-stage-detail">{stage.detail}</span>
                  </span>
                </button>
              );
            })}
          </nav>
          <div className="workbench-next-action" role="status" aria-live="polite">
            <span className="workbench-next-label">Next</span>
            <span className="truncate">{nextActionLabel}</span>
            <span className="workbench-mini-status" title={`Sequence conformance: ${strategyStatusLabel}`}>
              Route <strong>{strategyStatusLabel}</strong>
            </span>
            <span className="workbench-mini-status" title={`Physical checks: ${physicalStatusLabel}`}>
              Checks <strong>{physicalStatusLabel}</strong>
            </span>
            {simBadge && (
              <button
                type="button"
                data-testid="sim-state-badge"
                onClick={() => {
                  setWorkflowStage('review');
                  setTab('steps');
                  setShowSimPanel((visible) => !visible);
                  if (viewportWidth < 1100) setStepsDrawerOpen(true);
                }}
                className={`workbench-sim-status ${simBadge.status}`}
                title={simBadge.label}
              >
                {simBadge.status === 'passed_with_unchecked'
                  ? `Passed · ${simBadge.unchecked_items?.length ?? 0} unchecked`
                  : simBadge.label}
              </button>
            )}
          </div>
        </div>
      )}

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
        <div className="bg-amber-50 border-b border-amber-300 px-4 py-1.5 flex items-center justify-between gap-3 text-xs text-amber-950">
          <div className="flex items-center gap-2 flex-wrap">
            <AlertTriangle size={14} className="shrink-0 text-amber-600" />
            <span>
              <strong>{pendingDraft.isBackup ? 'Recoverable draft backup found' : 'Unsaved draft found'}</strong> (autosaved{' '}
              {new Date(pendingDraft.draft.saved_at).toLocaleString()}).
              {(() => {
                const d = pendingDraft.draft;
                const dSteps = d.sequence_source === 'recorded' && d.recorded_steps.length > 0 ? d.recorded_steps : d.steps;
                const dParts = new Set(dSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids))).size;
                const cParts = new Set(activeSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids))).size;
                return (
                  <span className="ml-1.5 px-1.5 py-0.5 rounded bg-white/80 border border-amber-300 text-[11px] font-medium">
                    Draft: {dSteps.length} steps ({dParts} parts) vs Saved: {activeSteps.length} steps ({cParts} parts)
                  </span>
                );
              })()}
              {pendingDraft.savedUpdatedAt &&
                (pendingDraft.savedIsNewer || new Date(pendingDraft.savedUpdatedAt) > new Date(pendingDraft.draft.saved_at)) && (
                  <span className="ml-1 font-semibold text-red-700">
                    Note: Saved project ({new Date(pendingDraft.savedUpdatedAt).toLocaleString()}) is newer — keeping Saved Project is recommended!
                  </span>
                )}
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              onClick={() => {
                const d = pendingDraft.draft;
                const recArr = d.recorded_steps ?? [];
                setResult((prev) =>
                  prev
                    ? {
                        ...prev,
                        steps: d.steps,
                        settings: d.settings,
                        recorded_sequence:
                          recArr.length > 0
                            ? { steps: recArr, updated_at: d.saved_at }
                            : prev.recorded_sequence,
                      }
                    : prev
                );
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
                      };
                    })
                    .filter((x) => Array.isArray(x.recordedSteps) && Array.isArray(x.autoSteps));
                setUndoStack(parseSnapList(d.undo_stack ?? []));
                setRedoStack(parseSnapList(d.redo_stack ?? []));
                setDirty(true);
                setPendingDraft(null);
                setSaveMsg('Draft restored');
              }}
              className="px-2.5 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold hover:bg-[#133b66]"
            >
              Restore Draft
            </button>
            <button
              onClick={() => {
                fetch(`/api/project/${result.file_hash}/draft?purge_backups=true`, { method: 'DELETE' }).catch(() => {});
                setPendingDraft(null);
              }}
              className="px-2.5 py-0.5 rounded border border-slate-300 bg-white hover:bg-slate-100 font-semibold text-slate-700"
            >
              Keep Saved Project
            </button>
          </div>
        </div>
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
            aria-label={`${workflowStage} workspace`}
            data-testid="stage-workspace"
            hidden={workflowStage === 'sequence'}
            style={isCompactViewport ? { height: stepsDrawerHeight } : { width: stepsPaneWidth }}
          >
            <div className="steps-workspace-heading">
              <div className="min-w-0">
                <div className="font-bold text-sm capitalize text-[#0B2A4A] truncate">{workflowStage}</div>
                <div className="text-[11px] text-slate-500 truncate">{result.assembly_name}</div>
              </div>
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
            {workflowStage === 'setup' && (
              <nav className="workbench-panel-tabs" aria-label="Setup sections">
                <button
                  type="button"
                  aria-current={setupPanelTab === 'overview' ? 'page' : undefined}
                  onClick={() => setSetupPanelTab('overview')}
                  className={setupPanelTab === 'overview' ? 'active' : ''}
                >
                  Overview
                </button>
                <button
                  type="button"
                  aria-current={setupPanelTab === 'parts' ? 'page' : undefined}
                  onClick={() => setSetupPanelTab('parts')}
                  className={setupPanelTab === 'parts' ? 'active' : ''}
                >
                  Parts &amp; roles
                </button>
                <button
                  type="button"
                  aria-current={setupPanelTab === 'joints' ? 'page' : undefined}
                  onClick={() => setSetupPanelTab('joints')}
                  className={setupPanelTab === 'joints' ? 'active' : ''}
                >
                  Joints <span>{setupJoints.filter((joint) => !joint.confirmed).length || ''}</span>
                </button>
              </nav>
            )}
            <div className="stage-panel-content">
              {workflowStage === 'setup' && (
                setupPanelTab === 'overview' ? (
                <div className="space-y-3">
                  <p className="text-xs leading-relaxed text-slate-600">
                    Confirm the assembly assumptions that affect step order and export quality.
                  </p>
                  <section className="stage-task-card">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <h3>Orientation</h3>
                        <p>
                          Base: {result.settings.anchor_part_no || baseSuggestion?.part_no || 'Needs confirmation'}
                        </p>
                        <p>Up axis: {result.settings.up_axis}</p>
                      </div>
                      <span className={`stage-status-chip ${result.settings.anchor_unit_id ? 'complete' : 'attention'}`}>
                        {result.settings.anchor_unit_id ? 'Confirmed' : baseSuggestion ? 'Suggested' : 'Needs setup'}
                      </span>
                    </div>
                    <BaseAxisBanner
                      anchorConfirmed={Boolean(result.settings.anchor_unit_id)}
                      baseSuggestion={baseSuggestion}
                      upAxis={result.settings.up_axis}
                      upAxisSuggested={result.settings.up_axis_suggested ?? null}
                      onConfirmBaseAndAxis={confirmBaseAndAxis}
                      onConfirmBase={confirmSuggestedBase}
                    />
                    <button
                      type="button"
                      onClick={() => {
                        setSettingsSection('assembly');
                        setShowSettings(true);
                      }}
                      className="stage-secondary-action"
                    >
                      Edit orientation settings
                    </button>
                  </section>
                  <section className="stage-task-card">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <h3>Part roles</h3>
                        <p>{Object.keys(result.settings.role_overrides ?? {}).length} role overrides · {result.top_level_bom.length} BOM items</p>
                      </div>
                      <span className="stage-status-chip">{Object.keys(result.settings.role_overrides ?? {}).length ? 'Reviewed' : 'Automatic'}</span>
                    </div>
                    <button type="button" onClick={() => setShowBomMetaModal(true)} className="stage-primary-action">
                      Review parts &amp; roles
                    </button>
                  </section>
                  <section className="stage-task-card">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <h3>Joints &amp; relationships</h3>
                        <p>
                          {setupJoints.filter((joint) => joint.confirmed).length}
                          {' of '}
                          {setupJoints.length} confirmed
                        </p>
                      </div>
                      <span className="stage-status-chip">
                        {setupJoints.some((joint) => !joint.confirmed)
                          ? 'Needs review'
                          : 'Ready'}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setWorkflowStage('review')}
                      className="stage-secondary-action"
                    >
                      Review joint checks
                    </button>
                  </section>
                  <button
                    type="button"
                    onClick={() => setShowSettings(true)}
                    className="text-xs font-semibold text-[#2563a6] hover:underline"
                  >
                    More project settings
                  </button>
                </div>
                ) : setupPanelTab === 'parts' ? (
                  <div className="space-y-3">
                    <section className="stage-task-card">
                      <div>
                        <h3>Parts &amp; roles</h3>
                        <p>{result.top_level_bom.length} BOM lines · {Object.keys(result.settings.role_overrides ?? {}).length} custom role assignments</p>
                      </div>
                      <button type="button" onClick={() => setShowBomMetaModal(true)} className="stage-primary-action">
                        Edit part roles
                      </button>
                    </section>
                    <div className="stage-empty-state">
                      Role changes and part metadata are saved with this project and flow through to the BOM export.
                    </div>
                  </div>
                ) : (
                  <div className="space-y-3">
                    <section className="stage-task-card">
                      <div>
                        <h3>Joints &amp; relationships</h3>
                        <p>{setupJoints.filter((joint) => joint.confirmed).length} confirmed · {setupJoints.filter((joint) => !joint.confirmed).length} unchecked</p>
                      </div>
                      <span className={`stage-status-chip ${setupJoints.some((joint) => !joint.confirmed) ? 'attention' : 'complete'}`}>
                        {setupJoints.some((joint) => !joint.confirmed) ? 'Needs confirmation' : 'Ready'}
                      </span>
                    </section>
                    {setupJoints.length > 0 ? (
                      <div className="space-y-2">
                        {setupJoints.map((joint) => (
                          <div key={joint.joint_id} className="stage-status-card">
                            <div className="min-w-0">
                              <strong className="block truncate">{joint.part_no} → {joint.host_part_no}</strong>
                              <span>{joint.kind} · {joint.count} item{joint.count === 1 ? '' : 's'}</span>
                            </div>
                            {joint.confirmed ? (
                              <span className="stage-status-chip complete">Confirmed</span>
                            ) : (
                              <button type="button" onClick={() => handleConfirmJointGroup(joint.group_key, true)} className="stage-secondary-action">
                                Confirm
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="stage-empty-state">No joint relationships have been detected for this assembly.</div>
                    )}
                    <button type="button" onClick={() => setWorkflowStage('review')} className="stage-secondary-action">
                      Open review checks
                    </button>
                  </div>
                )
              )}
              {workflowStage === 'review' && (
                <div className="space-y-3">
                  <div className="stage-status-grid">
                    <div className="stage-status-card">
                      <span>Conformance</span>
                      <strong>{strategyStatusLabel}</strong>
                    </div>
                    <div className="stage-status-card">
                      <span>Physical checks</span>
                      <strong>{physicalStatusLabel}</strong>
                    </div>
                    <div className="stage-status-card">
                      <span>Simulation</span>
                      <strong>{simBadge?.label ?? 'Not simulated'}</strong>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => void handleValidateSequence()}
                      disabled={validatingSeq || activeSteps.length === 0}
                      className="stage-primary-action"
                    >
                      {validatingSeq ? 'Checking…' : 'Run validation'}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleRunSimulation()}
                      disabled={activeSteps.length === 0 || (simJob !== null && simJob.status !== 'error')}
                      title="Run independent full-resolution kinematic & static build simulation"
                      className="stage-secondary-action"
                    >
                      {simJob && simJob.status !== 'error' ? `Simulating ${Math.round(simJob.progress)}%` : 'Run simulation'}
                    </button>
                  </div>
                  {reviewIssueCount > 0 && (
                    <button
                      type="button"
                      onClick={() => void handleAutoFixSequence()}
                      disabled={autoFixing || validatingSeq}
                      className="stage-secondary-action"
                    >
                      {autoFixing ? 'Repairing…' : 'Auto-fix eligible issues'}
                    </button>
                  )}
                  {sequenceDiagnostics.length > 0 || autoRecordWarnings.length > 0 || (result.settings.joints?.length ?? 0) > 0 ? (
                    <SequenceTriagePanel
                      validationNote={validationNote}
                      actionWarnings={autoRecordWarnings}
                      diagnostics={sequenceDiagnostics}
                      rungSummary={rungSummary}
                      rawWarningsCount={rawWarningsCount}
                      acceptedManualCount={acceptedManualCount}
                      autoFixing={autoFixing}
                      onAutoFixSequence={handleAutoFixSequence}
                      onAcceptManual={handleAcceptManualInsertion}
                      onJumpToDiagnostic={jumpToWarningTarget}
                      onDismissWarnings={() => {
                        setAutoRecordWarnings([]);
                        setRungSummary([]);
                      }}
                      joints={detectedJoints.length > 0 ? detectedJoints : result.settings.joints ?? []}
                      onConfirmJointGroup={handleConfirmJointGroup}
                      learnedRules={result.settings.learned_rules ?? []}
                      onSaveLearnedRule={handleSaveLearnedRule}
                      onRemoveLearnedRule={handleRemoveLearnedRule}
                      forcedPrecedence={forcedPrecedence}
                      deadlockSccs={deadlockSccs}
                      advancedMode={advancedMode}
                    />
                  ) : (
                    <div className="stage-empty-state">Run validation to check support, clearance, and sequence coverage.</div>
                  )}
                </div>
              )}
              {workflowStage === 'export' && (
                <div className="space-y-3">
                  <p className="text-xs leading-relaxed text-slate-600">
                    Choose an output. Readiness and warning acknowledgement are checked before export.
                  </p>
                  <section className="stage-output-card">
                    <div>
                      <h3>Instruction PDF</h3>
                      <p>Printable step-by-step assembly instructions with drawing sheets and a bill of materials.</p>
                      <span className={`stage-status-chip ${stageExportReadiness?.ready ? 'complete' : stageExportReadiness?.can_export === false ? 'attention' : ''}`}>
                        {stageExportReadinessLoading ? 'Checking readiness' : stageExportReadiness?.ready ? 'Ready' : stageExportReadiness?.can_export === false ? 'Blocked' : 'Readiness unknown'}
                      </span>
                    </div>
                    <button type="button" onClick={() => openExportModal('static')} className="stage-primary-action">Configure PDF</button>
                  </section>
                  <section className="stage-output-card">
                    <div><h3>Interactive 3D SOP</h3><p>Rotatable 3D model with step views; opens in Adobe Acrobat or Reader.</p></div>
                    <button type="button" onClick={() => openExportModal('3d')} className="stage-secondary-action">Configure 3D SOP</button>
                  </section>
                  <section className="stage-output-card">
                    <div><h3>Bill of materials</h3><p>Download an Excel workbook for this assembly.</p></div>
                    <button type="button" onClick={() => void downloadProjectExport('bom')} className="stage-secondary-action">Download BOM</button>
                  </section>
                  <section className="stage-output-card">
                    <div><h3>PNG instruction sheets</h3><p>Export page images for review or sharing.</p></div>
                    <button type="button" onClick={() => void downloadProjectExport('pngs')} className="stage-secondary-action">Download PNGs</button>
                  </section>
                  {stageExportReadinessError ? (
                    <div className="stage-empty-state" role="alert">
                      <strong>Could not check export readiness.</strong>
                      <span>{stageExportReadinessError}</span>
                      <button type="button" onClick={() => setStageExportReadinessRetryKey((key) => key + 1)} className="stage-secondary-action">
                        Retry readiness check
                      </button>
                    </div>
                  ) : stageExportReadinessLoading ? (
                    <div className="stage-empty-state" role="status">Checking export readiness for this build…</div>
                  ) : stageExportReadiness ? (
                    <div className={`stage-readiness-card ${stageExportReadiness.can_export === false ? 'blocked' : stageExportReadiness.ready ? 'ready' : 'warning'}`}>
                      <div className="flex items-center justify-between gap-2">
                        <strong>{stageExportReadiness.can_export === false ? 'Export blocked' : stageExportReadiness.ready ? 'Ready to export' : 'Review before export'}</strong>
                        <span>{stageExportReadiness.sequenced_leaf_count}/{stageExportReadiness.active_leaf_count} parts sequenced</span>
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
              )}
            </div>
          </section>
        )}

        {result && (
        <section
          className="steps-workspace-panel bg-white border-r border-slate-200 flex flex-col shrink-0"
          aria-label="Steps workspace"
          data-testid="steps-workspace"
          hidden={workflowStage !== 'sequence'}
          style={
            isCompactViewport
              ? { height: stepsDrawerHeight }
              : { width: stepsPaneWidth }
          }
        >
          <div className="steps-workspace-heading">
            <div className="min-w-0">
              <div className="font-bold text-sm text-[#0B2A4A] truncate">
                {tab === 'steps' ? (recordMode ? 'Record sequence' : 'Sequence') : tab === 'subs' ? 'Subassemblies' : 'Assembly tree'}
              </div>
              <div className="text-[11px] text-slate-500 truncate">
                {tab === 'steps' ? `${activeSteps.length} steps · ${result.total_instances} parts` : result.assembly_name}
              </div>
            </div>
            <button
              type="button"
              className="steps-drawer-close"
              aria-label="Close Steps workspace"
              title="Close Steps workspace"
              onClick={() => setStepsDrawerOpen(false)}
            >
              <X size={15} />
            </button>
          </div>
          <nav className="workbench-panel-tabs" aria-label="Sequence views">
            <button type="button" data-testid="workspace-nav-steps" aria-current={tab === 'steps' ? 'page' : undefined} onClick={() => selectWorkspaceTab('steps')} className={tab === 'steps' ? 'active' : ''}>
              Steps <span>{activeSteps.length}</span>
            </button>
            <button type="button" data-testid="workspace-nav-subs" aria-current={tab === 'subs' ? 'page' : undefined} onClick={() => selectWorkspaceTab('subs')} className={tab === 'subs' ? 'active' : ''}>
              Subassemblies <span>{result.subassemblies.length}</span>
            </button>
            <button type="button" data-testid="workspace-nav-tree" aria-current={tab === 'tree' ? 'page' : undefined} onClick={() => selectWorkspaceTab('tree')} className={tab === 'tree' ? 'active' : ''}>
              Tree <span>{result.tree.children.length}</span>
            </button>
          </nav>

          {result && tab === 'steps' && (
            <div className="px-2.5 py-1.5 border-b border-slate-200 bg-slate-50 space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between gap-1.5">
                <div className="flex items-center gap-1.5 min-w-0 flex-1">
                  <span className="font-semibold text-slate-600 shrink-0">Working Build:</span>
                  {variantsList.length > 0 ? (
                    <select
                      data-testid="variant-selector"
                      value={activeVariant?.variant_id ?? ''}
                      disabled={isExportRunning}
                      onChange={(e) => void handleSelectVariant(e.target.value)}
                      aria-label="Working build variant"
                      className="min-w-0 flex-1 px-1.5 py-0.5 rounded border border-slate-300 bg-white font-semibold text-[#0B2A4A] disabled:opacity-50"
                    >
                      {variantsList.map((v) => {
                        const vb = variantBadges[v.variant_id];
                        const statusLabel = vb ? ` • ${vb.status === 'passed' ? 'Verified' : vb.status === 'stale' ? 'Stale' : vb.status}` : '';
                        return (
                          <option key={v.variant_id} value={v.variant_id}>
                            {v.name} ({v.steps.length} steps{statusLabel})
                          </option>
                        );
                      })}
                    </select>
                  ) : (
                    <span className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white font-bold uppercase">
                      {sequenceSource === 'recorded' && recordedSteps.length > 0 ? 'Edited' : 'Auto'}
                    </span>
                  )}
                  <span
                    className={`px-1.5 py-0.5 rounded text-[11px] font-semibold shrink-0 ${
                      dirty ? 'bg-amber-100 text-amber-900' : 'bg-emerald-100 text-emerald-800'
                    }`}
                  >
                    {dirty ? 'Unsaved*' : 'Saved'}
                  </span>
                </div>
              </div>
              <div className="flex items-center gap-1 flex-wrap">
                <button
                  type="button"
                  data-testid="create-build-variant"
                  disabled={isExportRunning}
                  onClick={() =>
                    setVariantDialog({
                      mode: 'create',
                      name: `Build Option ${variantsList.length + 1}`,
                      sourceMode: 'duplicate',
                    })
                  }
                  className="px-2.5 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] font-semibold disabled:opacity-45"
                >
                  New build
                </button>
                <details className="variant-actions-menu">
                  <summary>Manage builds</summary>
                  <div className="variant-actions-panel">
                    {activeVariant && (
                      <>
                        <button
                          type="button"
                          disabled={isExportRunning}
                          onClick={() => void handleCreateVariant(`${activeVariant.name} (Copy)`, 'duplicate')}
                        >
                          Duplicate active build
                        </button>
                        <button
                          type="button"
                          disabled={isExportRunning}
                          onClick={() =>
                            setVariantDialog({
                              mode: 'rename',
                              name: activeVariant.name,
                              sourceMode: 'duplicate',
                            })
                          }
                        >
                          Rename active build
                        </button>
                        <button
                          type="button"
                          disabled={isExportRunning || variantsList.length <= 1}
                          onClick={() => handleDeleteVariant(activeVariant.variant_id)}
                          className="danger"
                        >
                          Delete active build
                        </button>
                      </>
                    )}
                    {variantsList.length >= 2 && (
                      <button type="button" onClick={() => setShowCompareBuildsModal(true)}>
                        <GitCompare size={13} /> Compare builds
                      </button>
                    )}
                  </div>
                </details>
              </div>
              {variantDialog && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (variantDialog.mode === 'create') {
                      void handleCreateVariant(variantDialog.name, variantDialog.sourceMode);
                    } else if (activeVariant) {
                      void handleRenameVariant(activeVariant.variant_id, variantDialog.name);
                    }
                    setVariantDialog(null);
                  }}
                  className="p-2 rounded border border-blue-200 bg-blue-50/70 space-y-1.5"
                >
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={variantDialog.name}
                      onChange={(e) =>
                        setVariantDialog((prev) => (prev ? { ...prev, name: e.target.value } : prev))
                      }
                      aria-label="Build variant name"
                      className="flex-1 px-2 py-1 rounded border border-slate-300 bg-white text-[#0B2A4A]"
                      autoFocus
                    />
                    {variantDialog.mode === 'create' && (
                      <select
                        value={variantDialog.sourceMode}
                        onChange={(e) =>
                          setVariantDialog((prev) =>
                            prev
                              ? { ...prev, sourceMode: e.target.value as 'duplicate' | 'baseline' | 'empty' }
                              : prev
                          )
                        }
                        aria-label="New build source"
                        className="px-1.5 py-1 rounded border border-slate-300 bg-white text-slate-700"
                      >
                        <option value="duplicate">Clone Active</option>
                        <option value="baseline">From Baseline</option>
                        <option value="empty">Empty</option>
                      </select>
                    )}
                    <button
                      type="submit"
                      className="px-2.5 py-1 rounded bg-[#0B2A4A] text-white font-semibold"
                    >
                      {variantDialog.mode === 'create' ? 'Create' : 'Save'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setVariantDialog(null)}
                      className="px-2 py-1 rounded border border-slate-300 bg-white text-slate-700"
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {result &&
            tab === 'steps' &&
            (result.settings.solver_rule_version ?? 2) < 3 &&
            (result.settings.joints?.length ?? 0) === 0 && (
              <div className="px-3 py-2 border-b border-amber-200 bg-amber-50 flex flex-wrap items-center justify-between gap-2 text-[11px] text-amber-900">
                <span>
                  Legacy validation rules skip joint and tool-access checks. Enabling current rules will not guess or add joints.
                </span>
                <button
                  type="button"
                  onClick={handleUpgradeValidationRules}
                  className="px-2 py-1 rounded border border-amber-400 bg-white font-semibold hover:bg-amber-100"
                >
                  Enable v3 validation
                </button>
              </div>
            )}

          <div className="flex-1 min-h-0 overflow-auto">
            {recordMode ? (
              <RecordSequencePanel
                rootTree={result.tree}
                mountingTree={result.mounting_tree ?? null}
                totalLeafCount={allLeaves.length}
                suppressedLeafIds={suppressedLeafSet}
                validating={validatingSeq}
                autoFixing={autoFixing}
                onValidateSequence={handleValidateSequence}
                onAutoFixSequence={handleAutoFixSequence}
                recordedSteps={recordedSteps}
                activeStepIdx={recStepIdx}
                selectedSeqUnitId={selectedSeqUnitId}
                selectionLevel={selectionLevel}
                matchIdenticalByGeometry={matchIdenticalByGeometry}
                showGhosts={showGhosts}
                xrayMode={xrayMode}
                canUndo={undoStack.length > 0}
                canRedo={redoStack.length > 0}
                units={result.settings.units}
                modelDiagMm={modelDiagMm}
                baseSuggestion={baseSuggestion}
                anchorConfirmed={Boolean(result.settings.anchor_unit_id)}
                upAxis={result.settings.up_axis}
                upAxisSuggested={result.settings.up_axis_suggested ?? null}
                onConfirmBaseAndAxis={confirmBaseAndAxis}
                onOpenBomRoles={() => setShowBomMetaModal(true)}
                matchReport={result.sequence_match_report ?? null}
                autoRecordJob={autoRecordJob}
                autoRecordWarnings={autoRecordWarnings}
                validationNote={validationNote}
                provenance={result.recorded_sequence?.provenance ?? null}
                simBadge={simBadge}
                diagnostics={sequenceDiagnostics}
                rungSummary={rungSummary}
                rawWarningsCount={rawWarningsCount}
                acceptedManualCount={acceptedManualCount}
                strategy={result.settings.sequence_strategy ?? 'auto'}
                categoryProfile={result.settings.category_profile ?? 'generic'}
                fastenerOrder={result.settings.fastener_order ?? 'after_host'}
                selectedStrategy={selectedStrategy}
                strategyScores={strategyScores}
                onChangeStrategy={(s) => updateSettings({ sequence_strategy: s })}
                onChangeCategoryProfile={(p) => updateSettings({ category_profile: p })}
                onChangeFastenerOrder={(f) => updateSettings({ fastener_order: f })}
                onStopUseBestAutoRecord={
                  autoRecordJob?.job_id
                    ? () => {
                        fetch(`/api/jobs/${autoRecordJob.job_id}/stop-use-best`, { method: 'POST' }).catch(() => {});
                      }
                    : undefined
                }
                onJumpToDiagnostic={jumpToWarningTarget}
                onAcceptManual={handleAcceptManualInsertion}
                joints={detectedJoints.length > 0 ? detectedJoints : result.settings.joints ?? []}
                onConfirmJointGroup={handleConfirmJointGroup}
                learnedRules={result.settings.learned_rules ?? []}
                onSaveLearnedRule={handleSaveLearnedRule}
                onRemoveLearnedRule={handleRemoveLearnedRule}
                forcedPrecedence={forcedPrecedence}
                deadlockSccs={deadlockSccs}
                lineAxis={result.settings.line_axis ?? null}
                exposureBandMargin={result.settings.exposure_band_margin ?? 0.25}
                onChangeLineAxis={(ax) => updateSettings({ line_axis: ax })}
                onChangeExposureBandMargin={(m) => updateSettings({ exposure_band_margin: m })}
                onDismissWarnings={() => {
                  setAutoRecordWarnings([]);
                  setRungSummary([]);
                }}
                hardwareClusters={hardwareClusters}
                onChangeSelectionLevel={setSelectionLevel}
                onToggleMatchGeometry={() => setMatchIdenticalByGeometry((v) => !v)}
                onToggleGhosts={() => setShowGhosts((v) => !v)}
                onToggleXray={() => setXrayMode((v) => !v)}
                onHideSelected={() => hideUnitLeaves(selectedSeqUnitId)}
                onIsolateSelected={() => isolateUnitLeaves(selectedSeqUnitId)}
                onUnhideAll={unhideAllLeaves}
                onUndo={performUndo}
                onRedo={performRedo}
                onConfirmBase={confirmSuggestedBase}
                onSelectStep={setRecStepIdx}
                onStartNewStep={() => {
                  const n = recordedSteps.length + 1;
                  const next: AssemblyStep[] = [
                    ...recordedSteps,
                    {
                      step_number: n,
                      title: `Step ${n} - Assembly group`,
                      notes: `Recorded sequence step ${n}.`,
                      bom: [],
                      parts: [],
                      source: 'manual',
                    },
                  ];
                  pushRecordedSteps(next);
                  setRecStepIdx(next.length - 1);
                }}
                onRenameStep={(idx, title) => {
                  const next = recordedSteps.map((s, i) => (i === idx ? { ...s, title, source: 'manual' as const } : s));
                  pushRecordedSteps(next);
                }}
                onSelectSeqPart={(uid) => {
                  setSelectedSeqUnitId(uid);
                  if (!uid) {
                    setHighlightedLeafIds(new Set());
                    setSelectedId(null);
                    return;
                  }
                  const sp = recordedSteps.flatMap((s) => s.parts).find((p) => p.unit_id === uid);
                  if (sp) {
                    setHighlightedLeafIds(new Set(sp.leaf_ids));
                    setSelectedId(sp.leaf_ids[0] ?? null);
                  }
                }}
                onRemoveSeqPart={(stepIdx, unitId) => {
                  const next = recordedSteps
                    .map((s, i) =>
                      i === stepIdx ? { ...s, parts: s.parts.filter((p) => p.unit_id !== unitId) } : s
                    )
                    .filter((s) => s.parts.length > 0);
                  pushRecordedSteps(next);
                  setRecStepIdx((prev) => Math.max(0, Math.min(prev, Math.max(0, next.length - 1))));
                }}
                onMoveSeqPart={(fromIdx, unitId, toIdx, toIndex) => {
                  const next = recordedSteps.map((s) => ({ ...s, parts: [...s.parts] }));
                  const pIdx = next[fromIdx]?.parts.findIndex((p) => p.unit_id === unitId) ?? -1;
                  if (pIdx < 0) return;
                  const targetStepRef = next[toIdx];
                  const [moved] = next[fromIdx].parts.splice(pIdx, 1);
                  const resetMoved = fromIdx !== toIdx
                    ? { ...moved, manual_insertion: false, manual_fingerprint: null }
                    : moved;
                  if (toIndex !== undefined) {
                    const adjIdx = fromIdx === toIdx && pIdx < toIndex ? toIndex - 1 : toIndex;
                    next[toIdx].parts.splice(Math.max(0, adjIdx), 0, resetMoved);
                  } else {
                    next[toIdx].parts.push(resetMoved);
                  }
                  const filtered = next.filter((s) => s.parts.length > 0);
                  pushRecordedSteps(filtered);
                  const newTargetIdx = filtered.indexOf(targetStepRef);
                  if (newTargetIdx >= 0) setRecStepIdx(newTargetIdx);
                  else setRecStepIdx((prev) => Math.max(0, Math.min(prev, Math.max(0, filtered.length - 1))));
                }}
                onInsertNode={(node, stepIdx, insertAt) => addNodesToRecorded([node], stepIdx, insertAt)}
                onUpdatePartDir={(stepIdx, unitId, dir, dist) => {
                  const next = recordedSteps.map((s, i) =>
                    i === stepIdx
                      ? {
                          ...s,
                          source: 'manual' as const,
                          parts: s.parts.map((p) =>
                            p.unit_id === unitId
                              ? {
                                  ...p,
                                  remove_dir: dir,
                                  explode_dist: dist ?? p.explode_dist,
                                  explode_override: true,
                                  manual_insertion: false,
                                  manual_fingerprint: null,
                                }
                              : p
                          ),
                        }
                      : s
                  );
                  pushRecordedSteps(next);
                }}
                onAutoRecord={(mode, granularity, strat) =>
                  handleAutoRecord(mode, granularity, undefined, undefined, strat)
                }
                onGroupFastener={handleGroupFastener}
                onWatchPlayback={() => {
                  setRecordMode(false);
                  setSequenceSource('recorded');
                  setBuildPlaybackMode(true);
                  setBuildCursor(0);
                  setBuildPlaying(true);
                }}
                onClearSequence={() => {
                  pushRecordedSteps([]);
                  setRecStepIdx(0);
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
                }}
                onRequestClearSequence={() => {
                  showConfirmModal({
                    title: 'Clear Sequence?',
                    scopeSummary: 'This will clear all recorded steps and reset the sequence.',
                    consequences: [
                      'All recorded steps will be removed',
                      'Can be undone with Ctrl+Z',
                    ],
                    confirmLabel: 'Clear Sequence',
                    danger: true,
                    onConfirm: () => {
                      pushRecordedSteps([]);
                      setRecStepIdx(0);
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
                onHighlightIn3D={(node) => {
                  const lids = gatherLeafNodes(node).map((l) => l.id);
                  setHighlightedLeafIds(new Set(lids));
                  setSelectedId(lids[0] ?? null);
                }}
                locateUnitId={locateUnitId}
                locatedLeafIds={locatedLeafIds}
                onLocatePart={(id) => handleLocatePart(id, false, 'card')}
                onFitSelected={handleFitSelected}
                advancedMode={advancedMode}
              />
            ) : tab === 'steps' ? (
              <StepListEditor
                advancedMode={advancedMode}
                steps={activeSteps}
                activeStepIdx={buildPlaybackMode ? (playbackCounterInfo?.stepIdx ?? 0) : activeStepIdx}
                canUndo={undoStack.length > 0}
                canRedo={redoStack.length > 0}
                validating={validatingSeq}
                autoFixing={autoFixing}
                validationNote={validationNote}
                actionWarnings={autoRecordWarnings}
                onDismissWarnings={() => {
                  setAutoRecordWarnings([]);
                  setRungSummary([]);
                }}
                diagnostics={sequenceDiagnostics}
                rungSummary={rungSummary}
                rawWarningsCount={rawWarningsCount}
                acceptedManualCount={acceptedManualCount}
                onAcceptManual={handleAcceptManualInsertion}
                joints={detectedJoints.length > 0 ? detectedJoints : result.settings.joints ?? []}
                onConfirmJointGroup={handleConfirmJointGroup}
                learnedRules={result.settings.learned_rules ?? []}
                onSaveLearnedRule={handleSaveLearnedRule}
                onRemoveLearnedRule={handleRemoveLearnedRule}
                forcedPrecedence={forcedPrecedence}
                deadlockSccs={deadlockSccs}
                strategy={result.settings.sequence_strategy ?? 'auto'}
                onChangeStrategy={(s) => updateSettings({ sequence_strategy: s })}
                onJumpToDiagnostic={jumpToWarningTarget}
                reachableNextCount={reachableNextUnitIds.length}
                hasRecordedSteps={sequenceSource === 'recorded' && recordedSteps.length > 0}
                autoRecordRunning={
                  !!autoRecordJob && (autoRecordJob.status === 'queued' || autoRecordJob.status === 'checking')
                }
                onResetToAuto={handleResetToAutoBaseline}
                onRerunSelectedSteps={(stepNums, stratOverride) => {
                  const topIds = new Set(result.tree.children.map((c) => c.id));
                  const usesLeaves = activeSteps.some((st) =>
                    st.parts.some((p) => p.node_type === 'part' && !topIds.has(p.unit_id))
                  );
                  void handleAutoRecord('selection', usesLeaves ? 'leaves' : 'units', stepNums, undefined, stratOverride);
                }}
                onHighlightReachable={() => {
                  setHighlightedLeafIds(new Set(reachableLeafSet));
                  const first = reachableLeafSet.values().next().value as string | undefined;
                  if (first) {
                    setSelectedId(first);
                    setFitSelectedSeq((s) => s + 1);
                  }
                }}
                onUndo={performUndo}
                onRedo={performRedo}
                onValidateSequence={handleValidateSequence}
                onAutoFixSequence={handleAutoFixSequence}
                onEnterRecordMode={() => {
                  setBuildPlaybackMode(false);
                  setBuildPlaying(false);
                  setIsPlaying(false);
                  setActiveSub(null);
                  setRecordMode(true);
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
                locateUnitId={locateUnitId}
                locatedLeafIds={locatedLeafIds}
                onMovePart={(fromIdx, unitId, toIdx) => {
                  if (activeSteps[fromIdx]?.locked || activeSteps[toIdx]?.locked) return;
                  const next = activeSteps.map((s) => ({ ...s, parts: [...s.parts] }));
                  const pIdx = next[fromIdx].parts.findIndex((p) => p.unit_id === unitId);
                  if (pIdx < 0) return;
                  const targetStepRef = next[toIdx];
                  const activeStepRef = activeStepIdx !== null ? next[activeStepIdx] : null;
                  const [moved] = next[fromIdx].parts.splice(pIdx, 1);
                  next[toIdx].parts.push({ ...moved, manual_insertion: false, manual_fingerprint: null });
                  const filtered = next.filter((s) => s.parts.length > 0);
                  updateActiveSteps(filtered);
                  if (activeStepRef) {
                    const keptIdx = filtered.indexOf(activeStepRef);
                    setActiveStepIdx(keptIdx >= 0 ? keptIdx : Math.max(0, filtered.indexOf(targetStepRef)));
                  }
                }}
                onReorderStep={(idx, delta) => {
                  const target = idx + delta;
                  if (target < 0 || target >= activeSteps.length) return;
                  if (activeSteps[idx]?.locked || activeSteps[target]?.locked) return;
                  const next = [...activeSteps];
                  [next[idx], next[target]] = [next[target], next[idx]];
                  updateActiveSteps(next);
                  setActiveStepIdx(target);
                }}
                onSplitStep={(idx) => {
                  const cur = activeSteps[idx];
                  if (cur.locked || cur.parts.length < 2) return;
                  const mid = Math.ceil(cur.parts.length / 2);
                  const s1 = { ...cur, source: 'manual' as const, parts: cur.parts.slice(0, mid) };
                  const s2 = {
                    ...cur,
                    source: 'manual' as const,
                    title: `${cur.title} (part 2)`,
                    parts: cur.parts.slice(mid),
                  };
                  const next = [...activeSteps];
                  next.splice(idx, 1, s1, s2);
                  updateActiveSteps(next);
                }}
                onMergeNext={(idx) => {
                  if (idx >= activeSteps.length - 1) return;
                  if (activeSteps[idx]?.locked || activeSteps[idx + 1]?.locked) return;
                  const next = [...activeSteps];
                  const merged = {
                    ...next[idx],
                    source: 'manual' as const,
                    parts: [...next[idx].parts, ...next[idx + 1].parts],
                  };
                  next.splice(idx, 2, merged);
                  updateActiveSteps(next);
                }}
                onToggleLock={(idx) => {
                  const next = activeSteps.map((step, index) =>
                    index === idx ? { ...step, locked: !step.locked } : step
                  );
                  updateActiveSteps(next);
                }}
              />
            ) : tab === 'tree' ? (
              <AssemblyTree
                tree={result.tree}
                hoveredId={hoveredId}
                selectedId={selectedId}
                onHover={setHoveredId}
                onSelect={setSelectedId}
              />
            ) : (
              <SubassemblyPanel
                subassemblies={result.subassemblies}
                singlePartSubassemblies={result.checks.single_part_subassemblies}
                activeSubassembly={activeSub}
                explodeFactor={explodeFactor}
                subassemblyCameras={result.settings.subassembly_cameras ?? {}}
                hardwareClusters={hardwareClusters}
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
          </div>

          {result && (qaWarningCount > 0 || suppressedLeafSet.size > 0) && (
            <div className="bg-[#FBF3D5] border-t border-[#0B2A4A]/30 text-[11px] text-[#0B2A4A]">
              <button
                onClick={() => setShowAllChecks((v) => !v)}
                className="w-full p-2 flex items-center justify-between gap-2 text-left hover:bg-[#f7ecc5]"
              >
                <span className="flex items-center gap-1.5 font-semibold">
                  <AlertTriangle size={13} className="shrink-0 text-[#E4572E]" />
                  Model QA Checks ({qaWarningCount} item{qaWarningCount === 1 ? '' : 's'}
                  {suppressedLeafSet.size > 0 ? `, ${suppressedLeafSet.size} suppressed` : ''})
                </span>
                {showAllChecks ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>
              {showAllChecks && (
                <div className="px-2.5 pb-2 max-h-44 overflow-auto space-y-1.5 text-[10px]">
                  {suppressedLeafSet.size > 0 && (
                    <div className="flex items-center justify-between bg-white/80 rounded px-1.5 py-1 border border-amber-300">
                      <span>{suppressedLeafSet.size} duplicate leaf(s) suppressed</span>
                      <button
                        onClick={() => updateSettings({ suppressed_leaf_ids: [] })}
                        className="font-semibold text-[#3F7CCB] hover:underline"
                      >
                        Restore All
                      </button>
                    </div>
                  )}
                  {result.checks.duplicates
                    .filter((d) => !(result.settings.ignored_qa_keys ?? []).includes(`dup:${d.part_no}`))
                    .map((d, i) => (
                      <div key={`dup-${i}`} className="bg-white/70 rounded p-1 border border-amber-200 space-y-1">
                        <div
                          className="cursor-pointer hover:underline font-medium"
                          onClick={() => {
                            const targetId = d.duplicate_pairs[0]?.[0] ?? null;
                            if (targetId) {
                              setSelectedId(targetId);
                              setFitSelectedSeq((s) => s + 1);
                            }
                          }}
                          title="Click to zoom to duplicate instance in 3D"
                        >
                          • {d.message}
                        </div>
                        <div className="flex items-center gap-1.5">
                          {d.duplicate_pairs.length > 0 && (
                            <button
                              onClick={() => {
                                const dupLeaves = d.duplicate_pairs.map((pair) => pair[1]);
                                updateSettings({
                                  suppressed_leaf_ids: Array.from(
                                    new Set([...(result.settings.suppressed_leaf_ids ?? []), ...dupLeaves])
                                  ),
                                });
                              }}
                              className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
                            >
                              Suppress Dup
                            </button>
                          )}
                          <button
                            onClick={() =>
                              updateSettings({
                                ignored_qa_keys: [...(result.settings.ignored_qa_keys ?? []), `dup:${d.part_no}`],
                              })
                            }
                            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-slate-600"
                          >
                            Ignore
                          </button>
                        </div>
                      </div>
                    ))}
                  {result.checks.unnamed_parts.length > 0 &&
                    !(result.settings.ignored_qa_keys ?? []).includes('unnamed') && (
                      <div className="bg-white/70 rounded p-1 border border-amber-200 space-y-1">
                        <div className="flex items-center justify-between gap-1">
                          <button
                            className="text-left hover:underline font-medium"
                            onClick={() => {
                              const targetId = result.checks.unnamed_parts[0];
                              setSelectedId(targetId);
                              setFitSelectedSeq((s) => s + 1);
                            }}
                          >
                            • Unnamed parts ({result.checks.unnamed_parts.length})
                          </button>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                const targetId = result.checks.unnamed_parts[0];
                                setSelectedId(targetId);
                                setFitSelectedSeq((s) => s + 1);
                                setUnnamedRenameId(targetId);
                                setUnnamedRenameText(
                                  result.settings.part_no_overrides?.[targetId] ?? ''
                                );
                              }}
                              className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
                            >
                              Rename
                            </button>
                            <button
                              onClick={() =>
                                updateSettings({ ignored_qa_keys: [...(result.settings.ignored_qa_keys ?? []), 'unnamed'] })
                              }
                              className="text-slate-500 hover:underline shrink-0"
                            >
                              Ignore
                            </button>
                          </div>
                        </div>
                        {unnamedRenameId && result.checks.unnamed_parts.includes(unnamedRenameId) && (
                          <div className="flex items-center gap-1">
                            <input
                              type="text"
                              value={unnamedRenameText}
                              onChange={(e) => setUnnamedRenameText(e.target.value)}
                              placeholder="Enter part number override…"
                              className="flex-1 px-1.5 py-0.5 border border-slate-300 rounded bg-white text-[10px]"
                            />
                            <button
                              type="button"
                              onClick={() => {
                                const trimmed = unnamedRenameText.trim();
                                if (!trimmed) return;
                                updateSettings({
                                  part_no_overrides: {
                                    ...(result.settings.part_no_overrides ?? {}),
                                    [unnamedRenameId]: trimmed,
                                  },
                                });
                                setUnnamedRenameId(null);
                                setUnnamedRenameText('');
                                setSaveMsg(`Renamed part to ${trimmed}`);
                              }}
                              className="px-1.5 py-0.5 rounded bg-[#3F7CCB] text-white font-semibold"
                            >
                              Save
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  {result.checks.zero_volume_parts.length > 0 &&
                    !(result.settings.ignored_qa_keys ?? []).includes('zero_vol') && (
                      <div className="flex items-center justify-between gap-1 bg-white/70 rounded p-1 border border-amber-200">
                        <button
                          type="button"
                          onClick={() => {
                            const firstName = result.checks.zero_volume_parts[0];
                            const idMatch = firstName.match(/\(([^)]+)\)\s*$/)?.[1];
                            const bareName = firstName.replace(/\s*\([^)]+\)\s*$/, '').trim();
                            const leaf = allLeaves.find(
                              (l) =>
                                (idMatch && l.id === idMatch) ||
                                l.part_no === bareName ||
                                l.step_name === bareName
                            );
                            if (leaf) {
                              setSelectedId(leaf.id);
                              setFitSelectedSeq((s) => s + 1);
                            }
                          }}
                          className="text-left hover:underline"
                          title="Click to focus zero-volume part in 3D"
                        >
                          • Zero-volume: {result.checks.zero_volume_parts.slice(0, 6).join(', ')}
                        </button>
                        <button
                          onClick={() =>
                            updateSettings({ ignored_qa_keys: [...(result.settings.ignored_qa_keys ?? []), 'zero_vol'] })
                          }
                          className="text-slate-500 hover:underline shrink-0"
                        >
                          Ignore
                        </button>
                      </div>
                    )}
                  {result.checks.no_contact_parts.length > 0 &&
                    !(result.settings.ignored_qa_keys ?? []).includes('no_contact') && (
                      <div className="flex items-center justify-between gap-1 bg-white/70 rounded p-1 border border-amber-200">
                        <button
                          type="button"
                          onClick={() => {
                            const firstName = result.checks.no_contact_parts[0];
                            const idMatch = firstName.match(/\(([^)]+)\)\s*$/)?.[1];
                            const bareName = firstName.replace(/\s*\([^)]+\)\s*$/, '').trim();
                            const leaf = allLeaves.find(
                              (l) =>
                                (idMatch && l.id === idMatch) ||
                                l.part_no === bareName ||
                                l.step_name === bareName
                            );
                            if (leaf) {
                              setSelectedId(leaf.id);
                              setFitSelectedSeq((s) => s + 1);
                            }
                          }}
                          className="text-left hover:underline"
                          title="Click to focus isolated part in 3D"
                        >
                          • Isolated (no contact): {result.checks.no_contact_parts.slice(0, 6).join(', ')}
                        </button>
                        <button
                          onClick={() =>
                            updateSettings({ ignored_qa_keys: [...(result.settings.ignored_qa_keys ?? []), 'no_contact'] })
                          }
                          className="text-slate-500 hover:underline shrink-0"
                        >
                          Ignore
                        </button>
                      </div>
                    )}
                </div>
              )}
              {simReport && (
                <div className="mt-1.5 flex flex-wrap gap-1.5 max-h-16 overflow-y-auto">
                    {simReport.disagreements
                      .filter((d) => d.kind === 'defect' || showToleranceAmbers)
                      .map((d) => (
                        <span
                          key={`${d.step_number}_${d.unit_id}_${d.kind}`}
                          className="px-2 py-0.5 rounded border border-amber-300 bg-amber-50 text-amber-800"
                        >
                          {d.kind === 'defect' ? 'Defect' : 'Tolerance amber'}: Step {d.step_number} {d.part_no}
                        </span>
                      ))}
                </div>
              )}
            </div>
          )}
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
            onDoubleClick={() => {
              setStepsPaneWidth(360);
              setStepsDrawerHeight(300);
              saveUserPreferences({ steps_pane_width: 360, steps_drawer_height: 300 });
            }}
            onKeyDown={handleWorkspaceResizeKeyDown}
            title="Drag to resize; use arrow keys to adjust; double-click to reset"
            style={isCompactViewport ? { bottom: stepsDrawerHeight } : undefined}
          />
        )}

        <div className="workbench-main-shell flex-1 flex flex-col min-w-0">
          <div className="flex-1 flex min-h-0 min-w-0">
          <main className="flex-1 relative min-h-0 min-w-0">
            {result && (
              <div className="workbench-canvas-mode-bar" role="group" aria-label="3D interaction mode" data-testid="canvas-mode-bar">
                <button
                  type="button"
                  data-testid="canvas-mode-edit"
                  aria-pressed={!recordMode && !buildPlaybackMode}
                  onClick={() => {
                    setWorkflowStage('sequence');
                    selectWorkspaceTab('steps');
                    setRecordMode(false);
                    setBuildPlaybackMode(false);
                    setBuildPlaying(false);
                    setIsPlaying(false);
                    setActiveSub(null);
                    setHighlightedLeafIds(new Set());
                    if (viewportWidth < 1100) setStepsDrawerOpen(true);
                  }}
                  title="Select and edit the sequence; double-click or press F to fit the selected part"
                >
                  Edit
                </button>
                <button
                  type="button"
                  data-testid="canvas-mode-record"
                  aria-pressed={recordMode}
                  onClick={() => {
                    setWorkflowStage('sequence');
                    setTab('steps');
                    setBuildPlaybackMode(false);
                    setBuildPlaying(false);
                    setIsPlaying(false);
                    setActiveSub(null);
                    setRecordMode((recording) => {
                      const next = !recording;
                      if (!next) setHighlightedLeafIds(new Set());
                      return next;
                    });
                    if (viewportWidth < 1100) setStepsDrawerOpen(true);
                  }}
                  title="Click parts in 3D to add them to the active step"
                >
                  {recordMode ? 'Stop recording' : 'Record'}
                </button>
                <button
                  type="button"
                  data-testid="canvas-mode-playback"
                  aria-pressed={buildPlaybackMode}
                  onClick={() => {
                    setRecordMode(false);
                    setIsPlaying(false);
                    setActiveSub(null);
                    setWorkflowStage('sequence');
                    setTab('steps');
                    setBuildPlaybackMode((playing) => {
                      const next = !playing;
                      if (next) {
                        setBuildCursor(0);
                        setBuildPlaying(false);
                      }
                      return next;
                    });
                    if (viewportWidth < 1100) setStepsDrawerOpen(true);
                  }}
                  title="Play through the assembly sequence"
                >
                  {buildPlaybackMode ? 'Exit playback' : 'Playback'}
                </button>
                <span className="workbench-mode-help">
                  {recordMode ? 'Click a part to add it' : buildPlaybackMode ? 'Review the sequence in 3D' : 'Select parts in 3D'}
                </span>
              </div>
            )}
            {result ? (
              <>
                {recordMode && (
                  <div className="absolute top-3 left-3 z-10 rounded-lg border border-slate-200 bg-white/95 p-2 shadow-sm">
                    <div className="mb-1 px-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                      View
                    </div>
                    <div className="flex flex-wrap items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setShowGhosts((ghosts) => !ghosts)}
                        aria-pressed={showGhosts}
                        title="Toggle ghosted parts"
                        className={`flex items-center gap-1 rounded border px-2 py-1 text-[11px] font-semibold ${
                          showGhosts
                            ? 'border-[#3F7CCB] bg-blue-50 text-[#0B2A4A]'
                            : 'border-slate-300 bg-white text-slate-600'
                        }`}
                      >
                        {showGhosts ? <Eye size={12} /> : <EyeOff size={12} />}
                        Ghosts
                      </button>
                      <button
                        type="button"
                        onClick={() => setXrayMode((xray) => !xray)}
                        aria-pressed={xrayMode}
                        title="Toggle X-Ray view"
                        className={`flex items-center gap-1 rounded border px-2 py-1 text-[11px] font-semibold ${
                          xrayMode
                            ? 'border-[#3F7CCB] bg-blue-50 text-[#0B2A4A]'
                            : 'border-slate-300 bg-white text-slate-600'
                        }`}
                      >
                        <Layers size={12} />
                        X-Ray
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          if (!selectedSeqUnitId) return;
                          const part = recordedSteps.flatMap((step) => step.parts)
                            .find((item) => item.unit_id === selectedSeqUnitId);
                          if (part) setHiddenLeafIds((hidden) => new Set([...hidden, ...part.leaf_ids]));
                        }}
                        disabled={!selectedSeqUnitId}
                        title="Hide selected part"
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 disabled:opacity-40"
                      >
                        Hide
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          if (!selectedSeqUnitId) return;
                          const part = recordedSteps.flatMap((step) => step.parts)
                            .find((item) => item.unit_id === selectedSeqUnitId);
                          if (part) setIsolatedLeafIds(new Set(part.leaf_ids));
                        }}
                        disabled={!selectedSeqUnitId}
                        title="Isolate selected part"
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 disabled:opacity-40"
                      >
                        Isolate
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setHiddenLeafIds(new Set());
                          setIsolatedLeafIds(null);
                          setHighlightedLeafIds(new Set());
                        }}
                        title="Show all parts"
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700"
                      >
                        Show All
                      </button>
                    </div>
                  </div>
                )}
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
                  hoveredId={hoveredId}
                  selectedId={selectedId}
                  hiddenLeafIds={hiddenLeafIds}
                  isolatedLeafIds={isolatedLeafIds}
                  suppressedLeafIds={suppressedLeafSet}
                  reachableLeafIds={reachableLeafSet}
                  fitSelectedSeq={fitSelectedSeq}
                  gizmoSpec={activeGizmoSpec}
                  onMeshLoadingChange={setMeshLoading}
                  onGizmoChange={(uid, dir, dist) => {
                    if (!activeStep || activeStepIdx === null) return;
                    const patched = activeStep.parts.map((p) =>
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
                    const nextSteps = [...activeSteps];
                    nextSteps[activeStepIdx] = { ...activeStep, source: 'manual', parts: patched };
                    updateActiveSteps(nextSteps, false);
                    if (gizmoCheckTimerRef.current) clearTimeout(gizmoCheckTimerRef.current);
                    gizmoCheckTimerRef.current = setTimeout(() => {
                      runLivePathCheck(result.file_hash, nextSteps, activeStepIdx, uid, dir);
                    }, 120);
                  }}
                  onGizmoCommit={(uid, dir, dist) => {
                    if (!activeStep || activeStepIdx === null) return;
                    const patched = activeStep.parts.map((p) =>
                      p.unit_id === uid
                        ? {
                            ...p,
                            remove_dir: dir,
                            explode_dist: dist,
                            explode_override: true,
                            manual_insertion: false,
                            manual_fingerprint: null,
                          }
                        : p
                    );
                    const nextSteps = [...activeSteps];
                    nextSteps[activeStepIdx] = { ...activeStep, source: 'manual', parts: patched };
                    updateActiveSteps(nextSteps, true);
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
                    selectWorkspaceTab('tree');
                    setSelectedId(id);
                  }}
                  onShowHelp={() => setShowHelpModal(true)}
                  onMeshesSettled={(settledHash) => {
                    if (thumbCapturedRef.current.has(settledHash)) return;
                    thumbCapturedRef.current.add(settledHash);
                    const png = capturePngRef.current?.();
                    if (!png) return;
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
                />
                {buildPlaybackMode && playbackCounterInfo && (
                  <div className="absolute top-3 left-3 space-y-1.5 max-w-md pointer-events-none">
                    {buildOverlays.counter && (
                      <div className="inline-block bg-[#0B2A4A] text-white px-3 py-1 rounded-md shadow text-xs font-bold">
                        Step {playbackCounterInfo.stepNum}/{playbackCounterInfo.totalSteps} — Part{' '}
                        {playbackCounterInfo.partNum}/{playbackCounterInfo.totalParts}
                      </div>
                    )}
                    {buildOverlays.titleNote && playbackCounterInfo.step && (
                      <div className="bg-white/95 border border-[#0B2A4A] rounded-lg px-3 py-2 shadow-sm text-xs">
                        <div className="font-bold text-[#0B2A4A]">{playbackCounterInfo.step.title}</div>
                        <div className="text-slate-600 mt-0.5">{playbackCounterInfo.step.notes}</div>
                      </div>
                    )}
                    {unsequencedWarningCount > 0 && (
                      <div className="bg-amber-50 border border-amber-300 text-amber-900 rounded px-2.5 py-1 text-[11px] font-semibold">
                        Warning: {unsequencedWarningCount} parts were never sequenced.
                      </div>
                    )}
                  </div>
                )}
                {!recordMode && !buildPlaybackMode && !activeSub && activeStep && activeStepIdx !== null && (
                  <ActiveStepInspector
                    step={activeStep}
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
                      if (uid && result && activeStep && activeStepIdx !== null) {
                        const part = activeStep.parts.find((pp) => pp.unit_id === uid);
                        if (part) {
                          runLivePathCheck(result.file_hash, activeSteps, activeStepIdx, uid, part.remove_dir);
                        }
                      }
                    }}
                    onCaptureCamera={() => captureCameraRef.current?.() ?? null}
                    onUpdateStep={(updated) => {
                      const next = [...activeSteps];
                      next[activeStepIdx] = updated;
                      updateActiveSteps(next);
                    }}
                    onApplyIdenticalAllSteps={(templates) => {
                      let touched = 0;
                      const next = activeSteps.map((st, idx) => {
                        if (st.locked && idx !== activeStepIdx) return st;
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
                      updateActiveSteps(next);
                      setSaveMsg(`Applied explode vectors to ${touched} identical part(s) across unlocked steps`);
                    }}
                    locateUnitId={locateUnitId}
                    locatedLeafIds={locatedLeafIds}
                  />
                )}
                {!recordMode && !buildPlaybackMode && activeSub && (
                  <div className="absolute top-3 left-3 bg-white/95 border border-[#0B2A4A] rounded-lg px-3 py-2 shadow-sm text-xs max-w-sm">
                    <div className="font-bold text-[#0B2A4A]">
                      Sub-assembly {activeSub.part_no} (Build {activeSub.qty_per_top_level})
                    </div>
                    <div className="text-slate-600 mt-0.5">
                      Base part (light blue): <strong>{activeSub.base_part_no}</strong> • Remaining parts (blue)
                    </div>
                  </div>
                )}
              </>
            ) : (
              <div className="home-page w-full h-full overflow-auto p-6 sm:p-8">
                <div className="home-page-content max-w-5xl mx-auto space-y-6">
                  <div className="home-page-heading">
                    <div>
                      <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#3F7CCB]">STEP-to-Assembly</p>
                      <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#0B2A4A]">Build clear assembly instructions</h1>
                      <p className="mt-1 text-sm text-slate-600">Import a STEP assembly or continue a recent project.</p>
                    </div>
                  </div>

                  <div className="home-import-card bg-white border border-slate-200 rounded-xl p-6 shadow-sm transition-colors">
                    <div className="flex flex-col md:flex-row items-center justify-between gap-6">
                      <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        className="flex-1 flex items-center gap-4 text-left cursor-pointer group"
                        data-testid="import-dropzone"
                      >
                        <div className="w-12 h-12 rounded-xl bg-sky-50 border border-sky-200 flex items-center justify-center shrink-0 group-hover:bg-sky-100 transition-colors">
                          <Upload size={22} className="text-[#3F7CCB]" />
                        </div>
                        <div>
                          <div className="text-sm font-bold text-[#0B2A4A] group-hover:text-[#3F7CCB] transition-colors">
                            Import a STEP assembly
                          </div>
                          <div className="text-xs text-slate-500 mt-1">
                            Drop a .step, .stp, or .stepasm file here, or choose it from your device.
                          </div>
                        </div>
                      </button>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={() => fileInputRef.current?.click()}
                          className="px-3.5 py-2 rounded-lg bg-[#0B2A4A] hover:bg-[#133b66] text-white text-xs font-semibold cursor-pointer shadow-sm"
                          data-testid="choose-step-file"
                        >
                          Choose File
                        </button>
                        <button
                          type="button"
                          onClick={loadSample}
                          className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-[#0B2A4A] text-xs font-semibold cursor-pointer"
                          data-testid="load-sample-assembly"
                        >
                          Try sample
                        </button>
                      </div>
                    </div>
                  </div>

                  <section className="home-projects-section">
                    <div className="flex items-center justify-between gap-3 mb-3 flex-wrap">
                      <h2 className="text-xs font-bold uppercase tracking-wide text-slate-600 flex items-center gap-1.5">
                        <FolderClock size={14} />
                        Recent projects <span className="font-normal normal-case">({recentProjects.length})</span>
                      </h2>
                      <div className="flex items-center gap-2">
                        {recentProjects.length > 0 && (
                          <div className="relative">
                            <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
                            <input
                              type="text"
                              value={projectFilter}
                              onChange={(e) => setProjectFilter(e.target.value)}
                              placeholder="Filter projects..."
                              className="pl-7 pr-2.5 py-1 rounded-md border border-slate-300 bg-white text-xs text-slate-700 w-48 focus:outline-none focus:border-[#3F7CCB]"
                            />
                          </div>
                        )}
                        <button
                          onClick={refreshRecentProjects}
                          className="text-xs font-semibold text-[#3F7CCB] hover:underline px-1.5 py-1 cursor-pointer"
                        >
                          Refresh
                        </button>
                      </div>
                    </div>
                    {recentProjects.length === 0 ? (
                      <div className="home-empty-state">
                        <strong>No projects yet</strong>
                        <span>Import a STEP assembly above or try the sample to get started.</span>
                      </div>
                    ) : filteredRecentProjects.length === 0 ? (
                      <div className="home-empty-state">
                        <strong>No matching projects</strong>
                        <span>Try another project name or source filename.</span>
                        <button type="button" onClick={() => setProjectFilter('')}>Clear search</button>
                      </div>
                    ) : (
                      <div className="home-project-grid">
                        {filteredRecentProjects.map((p) => (
                            <div
                              key={p.file_hash}
                              className="home-project-card"
                            >
                              <div
                                className="home-project-thumbnail"
                              >
                                {p.thumb_url ? (
                                  <img
                                    src={p.thumb_url}
                                    alt={p.assembly_name}
                                    className="w-full h-full object-contain bg-white"
                                  />
                                ) : (
                                  <div className="flex flex-col items-center gap-1 text-slate-300">
                                    <svg width="44" height="44" viewBox="0 0 48 48" fill="none" aria-hidden="true">
                                      <path d="M24 6L40 15V33L24 42L8 33V15L24 6Z" stroke="currentColor" strokeWidth="2" />
                                      <path d="M24 6V24M24 24L40 15M24 24L8 15M24 24V42" stroke="currentColor" strokeWidth="1.5" strokeDasharray="3 2" />
                                    </svg>
                                    <span className="text-[10px] font-medium text-slate-400">Open to generate preview</span>
                                  </div>
                                )}
                              </div>
                              <div className="p-3 flex-1 flex flex-col justify-between gap-2.5 text-xs">
                                <div>
                                  <div className="flex items-start justify-between gap-2">
                                    <div className="font-bold text-[#0B2A4A] truncate" title={p.assembly_name}>
                                      {p.assembly_name}
                                    </div>
                                    {p.updated_at && (
                                      <span className="text-[10px] text-slate-400 shrink-0">
                                        {new Date(p.updated_at).toLocaleDateString()}
                                      </span>
                                    )}
                                  </div>
                                  <div className="text-[11px] text-slate-500 truncate mt-0.5">{p.filename}</div>
                                  <div className="text-[10px] text-slate-600 mt-1.5 flex items-center gap-1.5 flex-wrap">
                                    <span className="px-1.5 py-0.5 rounded bg-slate-100 font-medium">{p.total_instances} parts</span>
                                    <span className="px-1.5 py-0.5 rounded bg-slate-100 font-medium">{p.subassembly_count} subs</span>
                                    {p.recorded_step_count > 0 && (
                                      <span className="px-1.5 py-0.5 rounded bg-sky-50 text-[#0B2A4A] font-semibold border border-sky-200">
                                        {p.recorded_step_count} rec steps
                                      </span>
                                    )}
                                    {p.has_draft && (
                                      <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-semibold">
                                        Draft
                                      </span>
                                    )}
                                  </div>
                                </div>
                                <div className="flex items-center justify-between pt-2 border-t border-slate-100">
                                  <button
                                    onClick={() => handleOpenRecent(p.file_hash)}
                                    className="px-3 py-1 rounded-md bg-[#0B2A4A] hover:bg-[#133b66] text-white text-[11px] font-semibold cursor-pointer"
                                    data-testid={`open-project-${p.file_hash}`}
                                  >
                                    {p.has_draft ? 'Resume draft' : 'Open project'}
                                  </button>
                                  <details className="project-card-menu">
                                    <summary aria-label={`More actions for ${p.assembly_name}`}>More</summary>
                                    <button
                                      type="button"
                                      onClick={() => handleDeleteRecent(p.file_hash)}
                                    >
                                      <Trash2 size={13} /> Remove from recent
                                    </button>
                                  </details>
                                </div>
                              </div>
                            </div>
                          ))}
                      </div>
                    )}
                  </section>
                </div>
              </div>
            )}
          </main>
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

          {result && showSimPanel && (simJob || simReport || simBadge) && (
            <div className="mx-3 mb-2 rounded-lg border border-slate-300 bg-white/95 p-2.5 text-xs shadow-md">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <ShieldCheck size={14} className="text-[#0B2A4A]" />
                  <strong className="text-[#0B2A4A]">Build Simulation</strong>
                  {simBadge && (
                    <span
                      className={`px-2 py-0.5 rounded font-semibold ${
                        simBadge.status === 'passed' || simBadge.status === 'passed_with_unchecked'
                          ? 'bg-emerald-100 text-emerald-800'
                          : simBadge.status === 'stale'
                            ? 'bg-amber-100 text-amber-800'
                            : simBadge.status === 'not_simulated'
                              ? 'bg-slate-100 text-slate-700'
                              : 'bg-red-100 text-red-800'
                      }`}
                      title={simBadge.assumptions.join(' | ')}
                    >
                      {simBadge.label} ({simBadge.step_state_hash || simBadge.saved_state_hash})
                    </span>
                  )}
                  {simReport && (
                    <span className="text-slate-600">
                      Sequence: {simReport.sequence_complete === false ? 'Incomplete' : 'Complete'} • Physical: {simReport.physical_verification_complete ? 'Verified' : 'Not verified'} •{' '}
                      {simReport.green_count}G / {simReport.amber_count}A / {simReport.red_count}R •{' '}
                      {simReport.total_elapsed_s}s • Held est. (info): {simReport.max_parts_held_estimate ?? 0}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {simJob && simJob.status !== 'error' && (
                    <>
                      <span className="text-slate-600">{simJob.stage}</span>
                      <button
                        onClick={handleCancelSimulation}
                        className="px-2 py-0.5 rounded bg-red-100 text-red-700 font-semibold cursor-pointer"
                      >
                        Cancel
                      </button>
                    </>
                  )}
                  {simJob?.status === 'error' && (
                    <span className="text-red-700 font-semibold">{simJob.error || simJob.stage}</span>
                  )}
                  {simReport && (
                    <>
                      <label className="flex items-center gap-1 cursor-pointer text-slate-700">
                        <input
                          type="checkbox"
                          checked={colorByVerdict}
                          onChange={(e) => setColorByVerdict(e.target.checked)}
                        />
                        Verdict Colors
                      </label>
                      <label className="flex items-center gap-1 cursor-pointer text-slate-700">
                        <input
                          type="checkbox"
                          checked={pauseOnViolation}
                          onChange={(e) => setPauseOnViolation(e.target.checked)}
                        />
                        Pause on Violation
                      </label>
                      <label className="flex items-center gap-1 cursor-pointer text-slate-700">
                        <input
                          type="checkbox"
                          checked={showToleranceAmbers}
                          onChange={(e) => setShowToleranceAmbers(e.target.checked)}
                        />
                        Show tolerance ambers
                      </label>
                    </>
                  )}
                  <button
                    onClick={() => setShowSimPanel(false)}
                    className="p-0.5 text-slate-500 hover:text-slate-800 cursor-pointer"
                    title="Hide simulation panel"
                  >
                    <X size={14} />
                  </button>
                </div>
              </div>
              {simReport && (
                <div className="mt-1.5 flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">
                  {simReport.steps.flatMap((sr, sIdx) =>
                    sr.parts
                      .filter((pr) => pr.verdict !== 'green')
                      .map((pr) => (
                        <button
                          key={`${sr.step_number}_${pr.unit_id}`}
                          onClick={() => {
                            setRecordMode(false);
                            setBuildPlaybackMode(true);
                            setBuildModeType('step');
                            setBuildPlaying(false);
                            setBuildCursor(sIdx);
                            setActiveStepIdx(sIdx);
                            const sp = playbackSteps[sIdx]?.parts.find((p) => p.unit_id === pr.unit_id);
                            if (sp) setHighlightedLeafIds(new Set(sp.leaf_ids));
                          }}
                          className={`px-2 py-0.5 rounded border text-[11px] font-semibold cursor-pointer ${
                            pr.verdict === 'red'
                              ? 'border-red-300 bg-red-50 text-red-800'
                              : 'border-amber-300 bg-amber-50 text-amber-800'
                          }`}
                          title={pr.reason}
                        >
                          Show 3D: Step {sr.step_number} {pr.part_no} ({pr.verdict.toUpperCase()} • {pr.confidence ?? 'heuristic'})
                        </button>
                      ))
                  )}
                </div>
              )}
            </div>
          )}

          {result && buildPlaybackMode ? (
            <BuildPlaybackBar
              steps={playbackSteps}
              mode={buildModeType}
              cursor={buildCursor}
              maxCursor={maxBuildCursor}
              isPlaying={buildPlaying}
              speed={buildSpeed}
              loop={buildLoop}
              overlays={buildOverlays}
              stepBoundaries={stepBoundaries}
              onChangeMode={(m) => {
                setBuildModeType(m);
                setBuildCursor(0);
                setBuildPlaying(false);
              }}
              onChangeCursor={(c) => {
                setBuildPlaying(false);
                setBuildCursor(Math.max(0, Math.min(maxBuildCursor, c)));
              }}
              onTogglePlay={() => {
                if (buildCursor >= maxBuildCursor) setBuildCursor(0);
                setBuildPlaying((p) => !p);
              }}
              onPrevPart={() => {
                setBuildPlaying(false);
                setBuildCursor((c) => Math.max(0, Math.floor(c) - 1));
              }}
              onNextPart={() => {
                setBuildPlaying(false);
                setBuildCursor((c) => Math.min(maxBuildCursor, Math.floor(c) + 1));
              }}
              onPrevStep={() => {
                setBuildPlaying(false);
                if (buildModeType === 'step') {
                  setBuildCursor((c) => Math.max(0, Math.floor(c) - 1));
                } else {
                  const curIdx = playbackCounterInfo?.stepIdx ?? 0;
                  setBuildCursor(stepBoundaries[Math.max(0, curIdx - 1)] ?? 0);
                }
              }}
              onNextStep={() => {
                setBuildPlaying(false);
                if (buildModeType === 'step') {
                  setBuildCursor((c) => Math.min(maxBuildCursor, Math.floor(c) + 1));
                } else {
                  const curIdx = playbackCounterInfo?.stepIdx ?? 0;
                  setBuildCursor(
                    curIdx + 1 < stepBoundaries.length ? stepBoundaries[curIdx + 1] : maxBuildCursor
                  );
                }
              }}
              onChangeSpeed={setBuildSpeed}
              onToggleLoop={() => setBuildLoop((l) => !l)}
              onToggleOverlay={(k) => setBuildOverlays((o) => ({ ...o, [k]: !o[k] }))}
            />
          ) : (
            result && (
              <StepTimeline
                steps={activeSteps}
                activeStepIdx={activeStepIdx}
                isPlaying={isPlaying}
                explodeFactor={explodeFactor}
                prevMode={prevMode}
                onSelectStep={(idx) => {
                  setActiveSub(null);
                  setActiveStepIdx(idx);
                }}
                onTogglePlay={() => {
                  setActiveSub(null);
                  if (activeStepIdx === null) setActiveStepIdx(0);
                  setIsPlaying((p) => !p);
                }}
                onExplodeChange={setExplodeFactor}
                onPrevModeChange={setPrevMode}
                onOpenBuildPlayback={() => {
                  setRecordMode(false);
                  setBuildPlaybackMode(true);
                  setBuildCursor(0);
                  setBuildPlaying(false);
                }}
              />
            )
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
          initialSourceHash={carryoverSourceHash}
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
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="project-settings-title"
            className="bg-white rounded-lg border border-slate-200 shadow-xl w-[min(560px,calc(100vw-24px))] max-h-[90vh] overflow-y-auto p-4 text-xs space-y-3"
          >
            <div id="project-settings-title" className="font-bold text-sm text-[#0B2A4A]">Project Settings</div>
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
                  onClick={() => {
                    setSettingsSection(section);
                  }}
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
                onChange={(e) => handleQuickRotateUpAxis(e.target.value as UpAxisChoice)}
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
                onChange={(e) => updateSettings({ units: e.target.value as UnitChoice })}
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
                onChange={(e) => updateSettings({ page_size: e.target.value as 'A3' | 'A4' })}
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
                onChange={(e) =>
                  updateSettings({ assembly_name_override: e.target.value || null })
                }
                className="border border-slate-300 rounded px-2 py-1 w-48"
              />
            </label>

            <label className="flex items-center justify-between">
              <span>Company Name (Title Block)</span>
              <input
                type="text"
                value={result.settings.company_name ?? ''}
                placeholder="Optional"
                onChange={(e) => updateSettings({ company_name: e.target.value || null })}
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
                  onChange={(e) => updateSettings({ doc_number: e.target.value || null })}
                  className="border border-slate-300 rounded px-2 py-1"
                />
              </label>
              <label className="flex flex-col gap-0.5">
                <span>Revision</span>
                <input
                  type="text"
                  value={result.settings.revision ?? ''}
                  placeholder="e.g. Rev B"
                  onChange={(e) => updateSettings({ revision: e.target.value || null })}
                  className="border border-slate-300 rounded px-2 py-1"
                />
              </label>
            </div>

            <div className="flex items-center justify-between gap-2">
              <span>Company Logo (PNG/JPEG ≤256KB)</span>
              <div className="flex items-center gap-1.5">
                {result.settings.logo_data_uri && (
                  <button
                    onClick={() => updateSettings({ logo_data_uri: null })}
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
                          updateSettings({ logo_data_uri: d.logo_data_uri ?? null });
                        } else {
                          setImportError('Logo rejected (only PNG/JPEG up to 256 KB allowed).');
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
                onChange={(e) => updateSettings({ export_language: e.target.value as ExportLanguage })}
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
                onChange={(e) => updateSettings({ monochrome_print: e.target.checked })}
              />
            </label>

            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                onClick={() => {
                  setShowSettings(false);
                  setShowBomMetaModal(true);
                }}
                className="px-2.5 py-1 rounded border border-slate-300 hover:bg-slate-50 font-semibold text-[#0B2A4A]"
              >
                Edit BOM Metadata (D2)
              </button>
              {recentProjects.filter((rp) => rp.file_hash !== result.file_hash).length > 0 && (
                <div className="flex items-center gap-1">
                  <select
                    value={carryoverSourceHash}
                    onChange={(e) => setCarryoverSourceHash(e.target.value)}
                    className="border border-slate-300 rounded px-1.5 py-1 max-w-[130px] text-[10px]"
                  >
                    <option value="">Carry over from Rev...</option>
                    {recentProjects
                      .filter((rp) => rp.file_hash !== result.file_hash)
                      .map((rp) => (
                        <option key={rp.file_hash} value={rp.file_hash}>
                          {rp.assembly_name}
                        </option>
                      ))}
                  </select>
                  <button
                    disabled={!carryoverSourceHash}
                    onClick={async () => {
                      if (!carryoverSourceHash) return;
                      const r = await fetch(`/api/project/${result.file_hash}/revision-carryover`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ source_hash: carryoverSourceHash }),
                      });
                      if (r.ok) {
                        const data = await r.json();
                        applyImportedResult(data.result);
                        setShowSettings(false);
                        setSaveMsg(`Carried over ${data.report?.matched_count ?? 0} matches`);
                      } else {
                        const err = await r.json().catch(() => ({}));
                        setImportError(err?.detail || `Revision carry-over failed (HTTP ${r.status}).`);
                      }
                    }}
                    className="px-2 py-1 rounded bg-[#3F7CCB] text-white font-semibold text-[10px] disabled:opacity-40"
                  >
                    Apply
                  </button>
                </div>
              )}
            </div>
              </>
            )}

            {(settingsSection === 'sequence' || settingsSection === 'advanced') && (
              <div className="space-y-3">
                {settingsSection === 'sequence' ? (
                  <>
                    <label className="flex items-center justify-between gap-3">
                      <span>Default generation strategy</span>
                      <select
                        value={result.settings.sequence_strategy ?? 'auto'}
                        onChange={(e) => updateSettings({ sequence_strategy: e.target.value as SequenceStrategyChoice })}
                        className="max-w-56 border border-slate-300 rounded px-2 py-1"
                      >
                        <option value="auto">Automatic (recommended)</option>
                        <option value="outside_in">Outside-in</option>
                        <option value="bottom_up">Bottom-up</option>
                        <option value="exposure_peel">Exposure peel</option>
                        <option value="subassembly_first">Subassembly first</option>
                        <option value="mounting_tree_dfs">Mounting tree (depth-first)</option>
                        <option value="mounting_tree_bfs">Mounting tree (breadth-first)</option>
                      </select>
                    </label>
                    <label className="flex items-center justify-between gap-3">
                      <span>Part profile</span>
                      <select
                        value={result.settings.category_profile ?? 'generic'}
                        onChange={(e) => updateSettings({ category_profile: e.target.value as CategoryProfileChoice })}
                        className="max-w-56 border border-slate-300 rounded px-2 py-1"
                      >
                        <option value="generic">General assembly</option>
                        <option value="enclosure">Enclosure</option>
                        <option value="mechanical_frame">Mechanical frame</option>
                        <option value="electrical_panel">Electrical panel</option>
                      </select>
                    </label>
                    <label className="flex items-center justify-between gap-3">
                      <span>Fastener placement</span>
                      <select
                        value={result.settings.fastener_order ?? 'after_host'}
                        onChange={(e) => updateSettings({ fastener_order: e.target.value as 'after_host' | 'batch_end' })}
                        className="max-w-56 border border-slate-300 rounded px-2 py-1"
                      >
                        <option value="after_host">After each host part</option>
                        <option value="batch_end">At the end of each group</option>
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
                        onChange={(e) => updateSettings({ tolerance_mm: Math.max(0.2, parseFloat(e.target.value) || 2.0) })}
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
                        onChange={(e) => updateSettings({ max_parts_per_step: Math.max(1, parseInt(e.target.value, 10) || 8) })}
                        className="border border-slate-300 rounded px-2 py-1 w-20"
                      />
                    </label>
                    <button
                      type="button"
                      onClick={handleRecomputeDirections}
                      className="w-full min-h-9 rounded border border-slate-300 hover:bg-slate-50 font-semibold text-[#0B2A4A]"
                    >
                      Recompute directions (preserve overrides)
                    </button>
                  </>
                ) : (
                  <>
                    <label className="flex items-center justify-between">
                      <span>Lock camera across steps</span>
                      <input
                        type="checkbox"
                        checked={result.settings.lock_camera}
                        onChange={(e) => updateSettings({ lock_camera: e.target.checked })}
                      />
                    </label>
                    <p className="text-slate-500">
                      Advanced display and solver tuning stays here so the everyday setup remains focused.
                    </p>
                  </>
                )}
              </div>
            )}

            <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-200">
              <button
                onClick={copyDiagnostics}
                className="px-2.5 py-1.5 rounded border border-slate-300 hover:bg-slate-50 text-slate-700 font-semibold flex items-center gap-1"
              >
                <Copy size={12} />
                Copy Diagnostics
              </button>
              <button
                onClick={async () => {
                  if (dirty) await saveProject();
                  setShowSettings(false);
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Save &amp; Close
              </button>
            </div>
          </div>
        </div>
      )}

      {showBomMetaModal && result && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-lg border border-slate-200 shadow-xl w-[640px] max-h-[82vh] flex flex-col p-4 text-xs space-y-3">
            <div className="flex items-center justify-between">
              <span className="font-bold text-sm text-[#0B2A4A]">BOM Enrichment &amp; Part Roles</span>
              <div className="flex items-center gap-2">
                <label className="px-2 py-1 rounded border border-slate-300 bg-slate-50 hover:bg-blue-50 text-[11px] font-semibold text-[#0B2A4A] cursor-pointer">
                  Import CSV/XLSX
                  <input
                    type="file"
                    accept=".csv,.tsv,.xlsx"
                    className="hidden"
                    onChange={async (e) => {
                      const f = e.target.files?.[0];
                      if (!f || !result) return;
                      const fd = new FormData();
                      fd.append('file', f);
                      const resp = await fetch(`/api/project/${result.file_hash}/bom-import-preview-file`, {
                        method: 'POST',
                        body: fd,
                      });
                      if (resp.ok) {
                        setBomPreviewData(await resp.json());
                      }
                      e.target.value = '';
                    }}
                  />
                </label>
                <button
                  onClick={() => {
                    setBomPreviewData(null);
                    setShowBomMetaModal(false);
                  }}
                  className="text-slate-400 hover:text-slate-700"
                >
                  <X size={16} />
                </button>
              </div>
            </div>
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
                        updateSettings({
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
                        setSaveMsg(`Applied ${bomPreviewData.matched.length} confirmed BOM updates`);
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
                      updateSettings({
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
                                nextRoles[b.part_no] = val as 'base' | 'upright' | 'deck' | 'inner' | 'panel' | 'door' | 'fastener';
                              }
                              updateSettings({ role_overrides: nextRoles });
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
                            placeholder="e.g. 304 SS"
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
            <div className="flex justify-end gap-2">
              <button
                onClick={async () => {
                  if (dirty) await saveProject();
                  setShowBomMetaModal(false);
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Save &amp; Close
              </button>
            </div>
          </div>
        </div>
      )}

      {showHelpModal && (
        <div
          className="fixed inset-0 bg-black/40 flex items-center justify-center z-50"
          onClick={() => setShowHelpModal(false)}
        >
          <div
            className="bg-white rounded-lg border border-slate-200 shadow-xl w-[360px] p-4 text-xs space-y-2.5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <span className="font-bold text-sm text-[#0B2A4A]">Keyboard Shortcuts</span>
              <button onClick={() => setShowHelpModal(false)} className="text-slate-400 hover:text-slate-700">
                <X size={15} />
              </button>
            </div>
            <div className="divide-y divide-slate-100 text-[11px]">
              {[
                ['F', 'Fit camera to selected part (or full model)'],
                ['H', 'Hide selected part'],
                ['I', 'Isolate selected part'],
                ['U', 'Show all hidden / isolated parts'],
                ['Shift + Drag', 'Box-select parts in Record Mode'],
                ['Ctrl+Z / Ctrl+Y', 'Undo / Redo recorded steps'],
                ['Esc', 'Clear selection / close dialog'],
                ['?', 'Toggle this shortcuts guide'],
              ].map(([keyLabel, desc]) => (
                <div key={keyLabel} className="py-1.5 flex items-center justify-between gap-3">
                  <span className="text-slate-700">{desc}</span>
                  <kbd className="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-300 font-mono text-[10px] font-semibold text-[#0B2A4A]">
                    {keyLabel}
                  </kbd>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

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
            Undo Delete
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
