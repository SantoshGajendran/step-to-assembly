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
  CircleDot,
  Clapperboard,
  ChevronDown,
  ChevronRight,
  FolderClock,
  Trash2,
  Copy,
  X,
  Search,
  Pencil,
  Box,
  Eye,
  GitCompare,
  ShieldCheck,
} from 'lucide-react';
import { CadViewer, BuildPlaybackState, RecordViewState } from './components/CadViewer';
import { AssemblyTree } from './components/AssemblyTree';
import { SubassemblyPanel } from './components/SubassemblyPanel';
import { StepTimeline } from './components/StepTimeline';
import { ActiveStepInspector, StepListEditor } from './components/StepEditorPanel';
import { ExportPdfModal } from './components/ExportPdfModal';
import { GlobalLoadingIndicator } from './components/GlobalLoadingIndicator';
import type { GlobalLoadingTask } from './components/GlobalLoadingIndicator';
import { LiveSheetPreview } from './components/LiveSheetPreview';
import { RevisionDiffModal } from './components/RevisionDiffModal';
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
  CategoryProfileChoice,
  ExportLanguage,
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

interface GlobalUndoEntry {
  sequenceSource: 'automatic' | 'recorded';
  autoSteps: AssemblyStep[];
  recordedSteps: AssemblyStep[];
}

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
  const [activeSub, setActiveSub] = useState<SubassemblySpec | null>(null);
  const [activeStepIdx, setActiveStepIdx] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [prevMode, setPrevMode] = useState<'grey' | 'transparent'>('grey');
  const [explodeFactor, setExplodeFactor] = useState(1.0);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Bidirectional locate state: single source of truth for "highlight this part everywhere".
  // Fill color stays owned by selection/verdict; locate renders as an outline/ring only
  // (see --color-locate token) so a located red collision part is still readable.
  const [locateUnitId, setLocateUnitId] = useState<string | null>(null);
  const [locatedLeafIds, setLocatedLeafIds] = useState<Set<string>>(new Set());
  const [locateStepIdx, setLocateStepIdx] = useState<number | null>(null);
  const [locateStepTitle, setLocateStepTitle] = useState<string | null>(null);
  const [locateSource, setLocateSource] = useState<'3d' | 'card' | 'search' | null>(null);
  const [dirty, setDirty] = useState(false);
  const [pendingUpAxisFrom, setPendingUpAxisFrom] = useState<UpAxisChoice | null>(null);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [projectFilter, setProjectFilter] = useState('');

  useEffect(() => {
    if (!saveMsg) return;
    const t = setTimeout(() => setSaveMsg(null), 3500);
    return () => clearTimeout(t);
  }, [saveMsg]);
  const [showSettings, setShowSettings] = useState(false);
  const [showAdvancedSettings, setShowAdvancedSettings] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);
  const [healthHints, setHealthHints] = useState<string[]>([]);
  const [healthData, setHealthData] = useState<HealthInfo | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [showAllChecks, setShowAllChecks] = useState(false);
  const [recentProjects, setRecentProjects] = useState<ProjectSummary[]>([]);
  const [dragOverUpload, setDragOverUpload] = useState(false);
  const [pendingDraft, setPendingDraft] = useState<{
    draft: ProjectDraft;
    savedUpdatedAt: string | null;
    savedIsNewer?: boolean;
    isBackup?: boolean;
  } | null>(null);
  const [fitSelectedSeq, setFitSelectedSeq] = useState(0);
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [showBomMetaModal, setShowBomMetaModal] = useState(false);
  const [showSheetPreview, setShowSheetPreview] = useState(false);
  const [showRevDiffModal, setShowRevDiffModal] = useState(false);
  const [unnamedRenameId, setUnnamedRenameId] = useState<string | null>(null);
  const [unnamedRenameText, setUnnamedRenameText] = useState('');
  const [validatingSeq, setValidatingSeq] = useState(false);
  const [autoFixing, setAutoFixing] = useState(false);
  const [validationNote, setValidationNote] = useState<string | null>(null);
  const [sequenceDiagnostics, setSequenceDiagnostics] = useState<SequenceDiagnosticIssue[]>([]);
  const [strategyScores, setStrategyScores] = useState<StrategyScore[]>([]);
  const [selectedStrategy, setSelectedStrategy] = useState<Exclude<SequenceStrategyChoice, 'auto'> | null>(null);
  const [rungSummary, setRungSummary] = useState<string[]>([]);
  const [rawWarningsCount, setRawWarningsCount] = useState(0);
  const [acceptedManualCount, setAcceptedManualCount] = useState(0);
  const [detectedJoints, setDetectedJoints] = useState<JointSpec[]>([]);
  const [forcedPrecedence, setForcedPrecedence] = useState<[string, string, string][]>([]);
  const [deadlockSccs, setDeadlockSccs] = useState<string[][]>([]);
  const [precedenceDag, setPrecedenceDag] = useState<PrecedenceDAG | null>(null);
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
  const thumbCapturedRef = useRef<Set<string>>(new Set());
  const captureCameraRef = useRef<(() => StepCamera | null) | null>(null);
  const gizmoCheckTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Single Sequence Source of Truth for Steps tab, Timeline, Viewer & Exports
  const [sequenceSource, setSequenceSource] = useState<'automatic' | 'recorded'>('automatic');

  // C1: Click-to-sequence recording state
  const [recordMode, setRecordMode] = useState(false);
  const [recordedSteps, setRecordedSteps] = useState<AssemblyStep[]>([]);
  const [recStepIdx, setRecStepIdx] = useState(0);
  const [undoStack, setUndoStack] = useState<GlobalUndoEntry[]>([]);
  const [redoStack, setRedoStack] = useState<GlobalUndoEntry[]>([]);
  const [selectionLevel, setSelectionLevel] = useState<SelectionLevel>('part');
  const [matchIdenticalByGeometry, setMatchIdenticalByGeometry] = useState(true);
  const [showGhosts, setShowGhosts] = useState(true);
  const [xrayMode, setXrayMode] = useState(false);
  const [hiddenLeafIds, setHiddenLeafIds] = useState<Set<string>>(new Set());
  const [isolatedLeafIds, setIsolatedLeafIds] = useState<Set<string> | null>(null);
  const [justAddedUnitIds, setJustAddedUnitIds] = useState<Set<string>>(new Set());
  const [highlightedLeafIds, setHighlightedLeafIds] = useState<Set<string>>(new Set());
  const [selectedSeqUnitId, setSelectedSeqUnitId] = useState<string | null>(null);
  const [baseSuggestion, setBaseSuggestion] = useState<BaseSuggestion | null>(null);
  const [autoRecordJob, setAutoRecordJob] = useState<JobStatus | null>(null);
  const [autoRecordWarnings, setAutoRecordWarnings] = useState<string[]>([]);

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
  const [simReport, setSimReport] = useState<SimulationReport | null>(null);
  const [simBadge, setSimBadge] = useState<SimulationBadge | null>(null);
  const [simJob, setSimJob] = useState<JobStatus | null>(null);
  const [pauseOnViolation, setPauseOnViolation] = useState(true);
  const [colorByVerdict, setColorByVerdict] = useState(true);
  const [showToleranceAmbers, setShowToleranceAmbers] = useState(false);
  const [showSimPanel, setShowSimPanel] = useState(false);
  const simTokenRef = useRef(0);
  const activeSimulationJobRef = useRef<string | null>(null);

  const uploadTokenRef = useRef(0);
  const autoRecordTokenRef = useRef(0);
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
    setSequenceSource(recSteps.length > 0 ? 'recorded' : 'automatic');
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

  const loadSample = async () => {
    if (dirty && !window.confirm('You have unsaved sequence or setting edits. Discard them and load sample?')) {
      return;
    }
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
      setImportError((data as unknown as { detail?: string }).detail || 'Failed to load sample');
      return;
    }
    setJob(data);
    pollJob(data.job_id, token);
  };

  const refreshRecentProjects = () => {
    fetch('/api/projects')
      .then((r) => r.json())
      .then((rows) => {
        if (Array.isArray(rows)) setRecentProjects(rows);
      })
      .catch(() => {});
  };

  const uploadFile = async (file: File) => {
    const ext = file.name.split('.').pop()?.toLowerCase() || '';
    if (ext !== 'step' && ext !== 'stp' && ext !== 'stepasm') {
      setImportError('Only .step, .stp, or .stepasm files are supported.');
      return;
    }
    if (dirty && !window.confirm('You have unsaved sequence or setting edits. Discard them and upload a new file?')) {
      return;
    }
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
        setImportError(
          (typeof data.detail === 'string' && data.detail) || `Upload rejected (${res.status}).`
        );
        return;
      }
      const jobData = data as unknown as JobStatus;
      setJob(jobData);
      pollJob(jobData.job_id, token);
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'Upload failed.');
    }
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    await uploadFile(file);
  };

  const handleOpenRecent = async (fileHash: string) => {
    if (dirty && !window.confirm('You have unsaved edits. Discard them and open the selected project?')) {
      return;
    }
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

  const handleDeleteRecent = async (fileHash: string) => {
    const res = await fetch(`/api/projects/${fileHash}`, { method: 'DELETE' });
    if (res.ok) {
      setRecentProjects((prev) => prev.filter((p) => p.file_hash !== fileHash));
      thumbCapturedRef.current.delete(fileHash);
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
          }
        : null;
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
          settings: nextResult.settings,
          up_axis_at_save:
            overrideUpAxisAtSave ?? pendingUpAxisFrom ?? nextResult.settings.up_axis,
        }),
      });
      if (res.ok) {
        const updated: ImportResult = await res.json();
        setResult(updated);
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

  const saveProject = async (): Promise<boolean> => {
    if (!result) return false;
    const updated = await saveProjectPayload(result, recordedSteps);
    return updated !== null;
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
    };
    setRedoStack((r) => [...r.slice(-29), curSnap]);
    setUndoStack((u) => u.slice(0, -1));
    setSequenceSource(prevSnap.sequenceSource);
    setResult({ ...result, steps: prevSnap.autoSteps });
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
    };
    setUndoStack((u) => [...u.slice(-29), curSnap]);
    setRedoStack((r) => r.slice(0, -1));
    setSequenceSource(nxtSnap.sequenceSource);
    setResult({ ...result, steps: nxtSnap.autoSteps });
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
        undo_stack: undoStack.slice(-25).map((s) => ({ ...s })),
        redo_stack: redoStack.slice(-25).map((s) => ({ ...s })),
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
    try {
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
      setSaveMsg('Copied diagnostics');
    } catch {
      window.prompt('Copy diagnostics JSON:', JSON.stringify(payload, null, 2));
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

  // Single activeSteps derived from sequenceSource (or recordedSteps when in Record Mode)
  const activeSteps = useMemo(() => {
    if (!result) return [];
    if (sequenceSource === 'recorded' && recordedSteps.length > 0) return recordedSteps;
    return result.steps;
  }, [result, sequenceSource, recordedSteps]);
  const activeStepsFingerprint = useMemo(() => JSON.stringify(activeSteps), [activeSteps]);

  useEffect(() => {
    simTokenRef.current += 1;
    if (activeSimulationJobRef.current) {
      fetch(`/api/jobs/${activeSimulationJobRef.current}/cancel`, { method: 'POST' }).catch(() => {});
      activeSimulationJobRef.current = null;
    }
    setSimReport(null);
    setSimBadge({
      status: 'not_simulated',
      label: 'Not simulated for the current project state',
      step_state_hash: '',
      saved_state_hash: '',
      simulator_version: '',
      assumptions: [],
    });
    setSimJob(null);
  }, [result?.file_hash, result?.tree, result?.settings, activeSteps, sequenceSource]);

  const sequenceReviewed =
    activeSteps.length > 0 && validatedSequenceFingerprint === activeStepsFingerprint;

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

  const pushGlobalSnap = () => {
    if (!result) return;
    setUndoStack((prev) => [
      ...prev.slice(-29),
      { sequenceSource, autoSteps: result.steps, recordedSteps },
    ]);
    setRedoStack([]);
  };

  const updateActiveSteps = (nextSteps: AssemblyStep[], recordUndo = true) => {
    if (!result) return;
    const renumbered = nextSteps.map((s, idx) => ({ ...s, step_number: idx + 1 }));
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
    setHighlightedLeafIds(lidSet);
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
      const res = await fetch(`/api/project/${result.file_hash}/validate-sequence`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ steps: activeSteps, settings: result.settings }),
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

  const updateSettings = (patch: Partial<ProjectSettings>) => {
    if (!result) return;
    const nextSettings = { ...result.settings, ...patch };
    setResult({
      ...result,
      units: nextSettings.units,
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

  const pushRecordedSteps = (next: AssemblyStep[]) => {
    pushGlobalSnap();
    setRecordedSteps(next.map((s, i) => ({ ...s, step_number: i + 1 })));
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
  };

  const handleAutoRecord = async (
    mode: 'full' | 'remaining' | 'selection',
    granularity: AutoRecordGranularity,
    selectedStepNumbers?: number[],
    overrideResult?: ImportResult,
    overrideStrategy?: SequenceStrategyChoice,
    overrideProfile?: CategoryProfileChoice,
    overrideFastenerOrder?: 'after_host' | 'batch_end'
  ) => {
    const targetResult = overrideResult ?? result;
    if (!targetResult) return;
    const baseSteps = overrideResult
      ? overrideResult.recorded_sequence?.steps ?? []
      : mode === 'selection'
      ? activeSteps
      : recordedSteps;
    if (mode === 'full' && baseSteps.some((step) => step.locked)) {
      setAutoRecordWarnings(['Full Auto-Record would overwrite locked steps. Unlock them or choose Auto-Record Remaining.']);
      return;
    }
    const effStrategy = overrideStrategy ?? targetResult.settings.sequence_strategy ?? 'auto';
    const effProfile = overrideProfile ?? targetResult.settings.category_profile ?? 'generic';
    const effFastenerOrder = overrideFastenerOrder ?? targetResult.settings.fastener_order ?? 'after_host';
    const uploadTok = uploadTokenRef.current;
    const recTok = ++autoRecordTokenRef.current;
    const targetHash = targetResult.file_hash;
    let res: Response;
    try {
      res = await fetch(`/api/project/${targetHash}/auto-record`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mode,
          granularity,
          existing_steps: baseSteps,
          selected_step_numbers: selectedStepNumbers ?? [],
          strategy: effStrategy,
          category_profile: effProfile,
          fastener_order: effFastenerOrder,
          settings: targetResult.settings,
        }),
      });
    } catch (error) {
      if (uploadTokenRef.current === uploadTok && autoRecordTokenRef.current === recTok) {
        setAutoRecordWarnings([
          error instanceof Error ? `Auto-Record request failed: ${error.message}` : 'Auto-Record request failed.',
        ]);
      }
      return;
    }
    if (uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) return;
    if (!res.ok) {
      const error = await res.json().catch(() => ({}));
      setAutoRecordWarnings([
        typeof error?.detail === 'string' ? error.detail : `Auto-Record was rejected (HTTP ${res.status}).`,
      ]);
      return;
    }
    const jobInit: JobStatus = await res.json();
    if (uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) return;
    setAutoRecordJob(jobInit);

    while (uploadTokenRef.current === uploadTok && autoRecordTokenRef.current === recTok) {
      const jr = await fetch(`/api/jobs/${jobInit.job_id}`);
      const jd: JobStatus = await jr.json();
      if (uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) break;
      setAutoRecordJob(jd);
      if (jd.status === 'done' && jd.result?.recorded_sequence) {
        const metaResp = await fetch(`/api/jobs/${jobInit.job_id}/auto-record-meta`);
        if (uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) break;
        if (metaResp.ok) {
          const meta = await metaResp.json();
          const diags: SequenceDiagnosticIssue[] = Array.isArray(meta.diagnostics) ? meta.diagnostics : [];
          setSequenceDiagnostics(diags);
          setAutoRecordWarnings([]);
          setRungSummary(Array.isArray(meta.rung_summary) ? meta.rung_summary : []);
          setSelectedStrategy((meta.selected_strategy as Exclude<SequenceStrategyChoice, 'auto'>) ?? null);
          setStrategyScores(Array.isArray(meta.strategy_scores) ? meta.strategy_scores : []);
          setRawWarningsCount(
            Number(
              meta.raw_warnings_count ??
                ((meta.support_warnings?.length ?? 0) + (meta.interlock_warnings?.length ?? 0))
            )
          );
          setAcceptedManualCount(Number(meta.accepted_manual_count ?? 0));
          if (Array.isArray(meta.joints)) setDetectedJoints(meta.joints);
          setForcedPrecedence(Array.isArray(meta.forced_precedence) ? meta.forced_precedence : []);
          setDeadlockSccs(Array.isArray(meta.deadlock_sccs) ? meta.deadlock_sccs : []);
          setPrecedenceDag(meta.precedence_dag ?? null);
          const unres = Number(meta.unresolved_count ?? diags.filter((d) => d.severity !== 'info').length);
          setValidationNote(
            unres === 0
              ? `Auto-Recorded (${meta.selected_strategy || effStrategy}): 0 unresolved issues.`
              : `Auto-Recorded (${meta.selected_strategy || effStrategy}): ${unres} unresolved root issue(s).`
          );
        }
        pushRecordedSteps(jd.result.recorded_sequence.steps);
        setSequenceSource('recorded');
        setJustAddedUnitIds(new Set());
        break;
      }
      if (jd.status === 'error') {
        setAutoRecordWarnings([jd.error || 'Auto-Record failed. Review sequence rules and try again.']);
        break;
      }
      if (jd.status === 'cancelled') break;
      await new Promise((r) => setTimeout(r, 250));
    }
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

  const handleCancelSimulation = async () => {
    simTokenRef.current += 1;
    if (simJob?.job_id) {
      await fetch(`/api/jobs/${simJob.job_id}/cancel`, { method: 'POST' }).catch(() => {});
    }
    activeSimulationJobRef.current = null;
    setSimJob(null);
  };

  const handleRunSimulation = async () => {
    if (!result || activeSteps.length === 0) return;
    const token = ++simTokenRef.current;
    setSimReport(null);
    setSimBadge(null);
    setShowSimPanel(true);
    setSimJob({ job_id: '', status: 'queued', progress: 0, stage: 'Starting simulation...' });
    try {
      const initRes = await fetch(`/api/project/${result.file_hash}/simulate-job`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          steps: activeSteps,
          settings: result.settings,
          use_saved: !dirty,
          sequence_source: sequenceSource,
        }),
      });
      if (!initRes.ok) throw new Error(`Simulation start failed (HTTP ${initRes.status})`);
      let job: JobStatus = await initRes.json();
      if (simTokenRef.current !== token) {
        fetch(`/api/jobs/${job.job_id}/cancel`, { method: 'POST' }).catch(() => {});
        return;
      }
      activeSimulationJobRef.current = job.job_id;
      setSimJob(job);

      while (job.status === 'queued' || job.status === 'checking' || job.status === 'parsing') {
        await new Promise((r) => setTimeout(r, 450));
        if (simTokenRef.current !== token) return;
        const pollRes = await fetch(`/api/jobs/${job.job_id}`);
        if (!pollRes.ok) break;
        job = await pollRes.json();
        setSimJob(job);
      }
      if (simTokenRef.current !== token) return;
      if (job.status === 'done') {
        const repRes = await fetch(`/api/jobs/${job.job_id}/simulate-report`);
        if (repRes.ok) {
          const rep: SimulationReport = await repRes.json();
          setSimReport(rep);
        }
        const badgeRes = await fetch(`/api/project/${result.file_hash}/simulation-badge`);
        if (badgeRes.ok) {
          setSimBadge(await badgeRes.json());
        }
        activeSimulationJobRef.current = null;
        setSimJob(null);
      }
    } catch (err) {
      if (simTokenRef.current === token) {
        activeSimulationJobRef.current = null;
        setSimJob({
          job_id: '',
          status: 'error',
          progress: 0,
          stage: 'Simulation failed',
          error: err instanceof Error ? err.message : 'Simulation failed',
        });
      }
    }
  };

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

  const cancelGlobalJob = async (jobId: string) => {
    try {
      const response = await fetch(`/api/jobs/${jobId}/cancel`, { method: 'POST' });
      if (!response.ok) throw new Error(`Cancel request failed (HTTP ${response.status}).`);
    } catch (error) {
      setImportError(error instanceof Error ? error.message : 'Could not cancel the background task.');
    }
  };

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
      <header className="h-12 bg-[#0B2A4A] text-white px-4 flex items-center justify-between shrink-0 shadow-sm">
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
        <div className="flex items-center gap-1.5 shrink-0">
          {result && (
            <>
              <button
                onClick={() => {
                  if (dirty && !window.confirm('Discard unsaved edits and return to Recent Projects?')) return;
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
                }}
                className="px-2.5 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                title="Recent Projects"
              >
                <FolderClock size={13} />
                Projects
              </button>
              <div className="flex items-center bg-white/10 p-0.5 rounded-lg border border-white/15">
                <button
                  onClick={() => {
                    setRecordMode(false);
                    setBuildPlaybackMode(false);
                    setBuildPlaying(false);
                    setIsPlaying(false);
                    setActiveSub(null);
                    setHighlightedLeafIds(new Set());
                  }}
                  className={`px-2 py-1 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                    !recordMode && !buildPlaybackMode
                      ? 'bg-white text-[#0B2A4A] shadow-sm'
                      : 'text-slate-200 hover:text-white'
                  }`}
                >
                  <Pencil size={12} />
                  Edit Steps
                </button>
                <button
                  onClick={() => {
                    setRecordMode((r) => {
                      const next = !r;
                      if (!next) setHighlightedLeafIds(new Set());
                      return next;
                    });
                    setBuildPlaybackMode(false);
                    setBuildPlaying(false);
                    setIsPlaying(false);
                    setActiveSub(null);
                  }}
                  className={`px-2 py-1 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                    recordMode
                      ? 'bg-[#E4572E] text-white shadow-sm'
                      : 'text-slate-200 hover:text-white'
                  }`}
                >
                  <CircleDot size={12} />
                  {recordMode ? 'Recording...' : 'Record Sequence'}
                </button>
                <button
                  onClick={() => {
                    setRecordMode(false);
                    setIsPlaying(false);
                    setActiveSub(null);
                    setBuildPlaybackMode((b) => {
                      const nxt = !b;
                      if (nxt) {
                        setBuildCursor(0);
                        setBuildPlaying(false);
                      }
                      return nxt;
                    });
                  }}
                  className={`px-2 py-1 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                    buildPlaybackMode
                      ? 'bg-emerald-500 text-white shadow-sm'
                      : 'text-slate-200 hover:text-white'
                  }`}
                >
                  <Clapperboard size={12} />
                  {buildPlaybackMode ? 'Exit Playback' : 'Build Playback'}
                </button>
                <button
                  onClick={handleRunSimulation}
                  disabled={!result || activeSteps.length === 0 || (simJob !== null && simJob.status !== 'error')}
                  className={`px-2 py-1 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                    simReport?.verdict === 'red'
                      ? 'bg-red-600 text-white'
                      : simReport?.verdict === 'amber'
                        ? 'bg-amber-600 text-white'
                        : simReport?.verdict === 'green'
                          ? 'bg-emerald-600 text-white'
                          : 'text-slate-200 hover:text-white'
                  } disabled:opacity-50`}
                  title="Run independent full-resolution kinematic & static build simulation"
                >
                  <ShieldCheck size={12} />
                  {simJob && simJob.status !== 'error' ? `Sim ${Math.round(simJob.progress)}%` : 'Simulate'}
                </button>
              </div>
              <div className="w-px h-5 bg-white/20 mx-0.5" />
              <button
                onClick={saveProject}
                className={`px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                  dirty ? 'bg-emerald-600 hover:bg-emerald-500 text-white' : 'bg-white/10 hover:bg-white/20'
                }`}
              >
                <Save size={13} />
                {dirty ? 'Save Edits*' : 'Save'}
              </button>
              <button
                onClick={resetProject}
                className="px-2 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                title="Reset sequence to auto-inferred"
              >
                <RotateCcw size={13} />
              </button>
              <button
                onClick={() => setShowSettings(true)}
                className="px-2 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                title="Project Settings"
              >
                <Settings size={13} />
              </button>
              <button
                type="button"
                onClick={() => setShowSheetPreview((v) => !v)}
                className={`px-2 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                  showSheetPreview
                    ? 'bg-[#3F7CCB] text-white'
                    : 'bg-white/10 hover:bg-white/20'
                }`}
                title="Toggle Live 2D PDF Sheet Preview beside 3D viewport"
              >
                <Eye size={13} />
                Sheet Preview
              </button>
              {recentProjects.filter((rp) => rp.file_hash !== result.file_hash).length > 0 && (
                <button
                  type="button"
                  onClick={() => setShowRevDiffModal(true)}
                  className="px-2 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                  title="Compare & carry over sequence from another revision"
                >
                  <GitCompare size={13} />
                  Rev Diff
                </button>
              )}
              <div className="w-px h-5 bg-white/20 mx-0.5" />
              <button
                onClick={() => setShowExportModal(true)}
                className="px-2.5 py-1.5 rounded-md bg-[#E4572E] hover:bg-[#cc4a23] text-xs font-semibold flex items-center gap-1 cursor-pointer shadow-sm transition-colors"
              >
                <FileDown size={13} />
                Export PDF
              </button>
              <button
                onClick={async () => {
                  if (dirty && !(await saveProject())) return;
                  const idsParam = result.settings.included_subassembly_ids
                    ? `&included_subassembly_ids=${encodeURIComponent(result.settings.included_subassembly_ids.join(','))}`
                    : '';
                  const a = document.createElement('a');
                  a.href = `/api/export/${result.file_hash}/pngs?sequence_source=${sequenceSource}&include_subassemblies=${result.settings.include_subassemblies}${idsParam}`;
                  a.download = `${result.assembly_name}_Sheets_PNG.zip`;
                  document.body.appendChild(a);
                  a.click();
                  a.remove();
                }}
                className="px-2 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                title="Export step PNG snapshots"
              >
                <ImageDown size={13} />
                PNGs
              </button>
              <button
                onClick={async () => {
                  if (dirty && !(await saveProject())) return;
                  const a = document.createElement('a');
                  a.href = `/api/export/${result.file_hash}/bom.xlsx`;
                  a.download = `${result.assembly_name}_BOM.xlsx`;
                  document.body.appendChild(a);
                  a.click();
                  a.remove();
                }}
                className="px-2 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
                title="Download Excel BOM"
              >
                <FileSpreadsheet size={13} />
                BOM
              </button>
              <div className="w-px h-5 bg-white/20 mx-0.5" />
            </>
          )}
        </div>
      </header>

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
              onClick={copyDiagnostics}
              className="text-[11px] font-semibold px-2 py-0.5 rounded border border-red-300 bg-white hover:bg-red-100 flex items-center gap-1"
            >
              <Copy size={11} />
              Copy Diagnostics
            </button>
            <button
              onClick={() => setImportError(null)}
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
                      return { sequenceSource: src, autoSteps: autoS, recordedSteps: rec };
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

      <div className="flex-1 flex min-h-0">
        {result && (
        <aside className="w-80 bg-white border-r border-slate-200 flex flex-col shrink-0">
          <div className="flex border-b border-slate-200 text-xs font-semibold">
            <button
              onClick={() => setTab('steps')}
              className={`flex-1 py-2 flex items-center justify-center gap-1 border-b-2 ${
                tab === 'steps'
                  ? 'border-[#0B2A4A] text-[#0B2A4A] bg-slate-50'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              <ListOrdered size={13} />
              Steps ({activeSteps.length})
            </button>
            <button
              onClick={() => setTab('subs')}
              className={`flex-1 py-2 flex items-center justify-center gap-1 border-b-2 ${
                tab === 'subs'
                  ? 'border-[#0B2A4A] text-[#0B2A4A] bg-slate-50'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              <Layers size={13} />
              Subs ({result?.subassemblies.length ?? 0})
            </button>
            <button
              onClick={() => setTab('tree')}
              className={`flex-1 py-2 flex items-center justify-center gap-1 border-b-2 ${
                tab === 'tree'
                  ? 'border-[#0B2A4A] text-[#0B2A4A] bg-slate-50'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              <FolderTree size={13} />
              Tree
            </button>
          </div>

          {result && !recordMode && tab === 'steps' && (
            <div className="px-2.5 py-1.5 border-b border-slate-200 bg-slate-50 flex items-center justify-between text-[11px]">
              <span className="font-semibold text-slate-600 flex items-center gap-1.5">
                Active Sequence
                <span
                  className={`px-1.5 py-0.2 rounded text-[9px] font-bold uppercase ${
                    sequenceSource === 'recorded' && recordedSteps.length > 0
                      ? 'bg-[#3F7CCB] text-white'
                      : 'bg-[#0B2A4A] text-white'
                  }`}
                >
                  {sequenceSource === 'recorded' && recordedSteps.length > 0 ? 'Edited' : 'Auto'}
                </span>
              </span>
              {sequenceSource === 'recorded' && recordedSteps.length > 0 && (
                <button
                  type="button"
                  onClick={handleResetToAutoBaseline}
                  className="px-2 py-0.5 rounded border border-slate-300 bg-white hover:bg-amber-50 text-slate-700 font-semibold text-[10px]"
                  title="Restore baseline Auto sequence (undoable)"
                >
                  Reset to Auto
                </button>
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
                matchReport={result.sequence_match_report ?? null}
                autoRecordJob={autoRecordJob}
                autoRecordWarnings={autoRecordWarnings}
                validationNote={validationNote}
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
                onToggleGhosts={() => setShowGhosts((g) => !g)}
                onToggleXray={() => setXrayMode((x) => !x)}
                onHideSelected={() => {
                  if (!selectedSeqUnitId) return;
                  const sp = recordedSteps.flatMap((s) => s.parts).find((p) => p.unit_id === selectedSeqUnitId);
                  if (sp) setHiddenLeafIds((prev) => new Set([...prev, ...sp.leaf_ids]));
                }}
                onIsolateSelected={() => {
                  if (!selectedSeqUnitId) return;
                  const sp = recordedSteps.flatMap((s) => s.parts).find((p) => p.unit_id === selectedSeqUnitId);
                  if (sp) setIsolatedLeafIds(new Set(sp.leaf_ids));
                }}
                onUnhideAll={() => {
                  setHiddenLeafIds(new Set());
                  setIsolatedLeafIds(null);
                  setHighlightedLeafIds(new Set());
                }}
                onUndo={performUndo}
                onRedo={performRedo}
                onConfirmBase={() => {
                  if (!baseSuggestion?.unit_id) return;
                  const u = nodeById.get(baseSuggestion.unit_id);
                  if (u) addNodesToRecorded([u], 0);
                }}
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
                onHighlightIn3D={(node) => {
                  const lids = gatherLeafNodes(node).map((l) => l.id);
                  setHighlightedLeafIds(new Set(lids));
                  setSelectedId(lids[0] ?? null);
                }}
                locateUnitId={locateUnitId}
                locatedLeafIds={locatedLeafIds}
                onLocatePart={(id) => handleLocatePart(id, false, 'card')}
                onFitSelected={handleFitSelected}
              />
            ) : tab === 'steps' ? (
              <StepListEditor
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
        </aside>
        )}

        <div className="flex-1 flex flex-col min-w-0">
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
                    setTab('tree');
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
              <div className="w-full h-full overflow-auto p-6 sm:p-8 bg-gradient-to-b from-slate-50 to-slate-100">
                <div className="max-w-5xl mx-auto space-y-6">
                  <div className="bg-white border-2 border-dashed border-slate-300 hover:border-[#3F7CCB] rounded-2xl p-7 shadow-sm transition-colors">
                    <div className="flex flex-col md:flex-row items-center justify-between gap-6">
                      <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        className="flex-1 flex items-center gap-4 text-left cursor-pointer group"
                      >
                        <div className="w-12 h-12 rounded-xl bg-sky-50 border border-sky-200 flex items-center justify-center shrink-0 group-hover:bg-sky-100 transition-colors">
                          <Upload size={22} className="text-[#3F7CCB]" />
                        </div>
                        <div>
                          <div className="text-base font-bold text-[#0B2A4A] group-hover:text-[#3F7CCB] transition-colors">
                            Drop a .step / .stp / .stepasm file here or click to import
                          </div>
                          <div className="text-xs text-slate-500 mt-1">
                            AP203 &amp; AP214 CAD assemblies • geometry collision solver • interactive 3D SOP &amp; vector A3/A4 PDF
                          </div>
                        </div>
                      </button>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={() => fileInputRef.current?.click()}
                          className="px-3.5 py-2 rounded-lg bg-[#0B2A4A] hover:bg-[#133b66] text-white text-xs font-semibold cursor-pointer shadow-sm"
                        >
                          Choose File
                        </button>
                        <button
                          type="button"
                          onClick={loadSample}
                          className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-[#0B2A4A] text-xs font-semibold cursor-pointer"
                        >
                          Try Sample Assembly
                        </button>
                      </div>
                    </div>
                    <div className="mt-5 pt-4 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-3 gap-2 text-[11px] text-slate-600">
                      <div className="flex items-center gap-2 bg-slate-50 rounded-lg px-3 py-1.5">
                        <span className="w-5 h-5 rounded-full bg-[#0B2A4A] text-white font-bold text-[10px] flex items-center justify-center shrink-0">1</span>
                        <span>Import STEP or open a cached assembly</span>
                      </div>
                      <div className="flex items-center gap-2 bg-slate-50 rounded-lg px-3 py-1.5">
                        <span className="w-5 h-5 rounded-full bg-[#3F7CCB] text-white font-bold text-[10px] flex items-center justify-center shrink-0">2</span>
                        <span>Auto-sequence, drag 3D arrows &amp; validate</span>
                      </div>
                      <div className="flex items-center gap-2 bg-slate-50 rounded-lg px-3 py-1.5">
                        <span className="w-5 h-5 rounded-full bg-[#E4572E] text-white font-bold text-[10px] flex items-center justify-center shrink-0">3</span>
                        <span>Export shop-floor PDF, BOM XLSX &amp; 3D SOP</span>
                      </div>
                    </div>
                  </div>

                  <div>
                    <div className="flex items-center justify-between gap-3 mb-3 flex-wrap">
                      <h2 className="text-xs font-bold uppercase tracking-wide text-slate-600 flex items-center gap-1.5">
                        <FolderClock size={14} />
                        Recent Cached Projects ({recentProjects.length})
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
                      <div className="bg-white border border-slate-200 rounded-xl p-8 text-center text-xs text-slate-500">
                        No cached projects yet — drop a STEP file above or click Try Sample Assembly.
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5">
                        {recentProjects
                          .filter((p) => {
                            const q = projectFilter.trim().toLowerCase();
                            if (!q) return true;
                            return (
                              p.assembly_name.toLowerCase().includes(q) ||
                              p.filename.toLowerCase().includes(q)
                            );
                          })
                          .map((p) => (
                            <div
                              key={p.file_hash}
                              className="bg-white border border-slate-200 rounded-xl overflow-hidden shadow-sm hover:shadow-md hover:border-[#3F7CCB] transition-all flex flex-col"
                            >
                              <div
                                onClick={() => handleOpenRecent(p.file_hash)}
                                className="h-32 bg-gradient-to-br from-slate-50 to-slate-100 flex items-center justify-center cursor-pointer overflow-hidden border-b border-slate-100 relative"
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
                                  >
                                    Open
                                  </button>
                                  <button
                                    onClick={() => handleDeleteRecent(p.file_hash)}
                                    className="p-1.5 rounded-md text-slate-400 hover:text-red-600 hover:bg-red-50 cursor-pointer"
                                    title="Remove cached project"
                                  >
                                    <Trash2 size={13} />
                                  </button>
                                </div>
                              </div>
                            </div>
                          ))}
                      </div>
                    )}
                  </div>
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
                        simBadge.status === 'passed'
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
          activeStep={activeStep}
          activeSequenceSource={sequenceSource}
          recordedSteps={recordedSteps}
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

      {showSettings && result && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-lg border border-slate-200 shadow-xl w-[420px] p-4 text-xs space-y-3">
            <div className="font-bold text-sm text-[#0B2A4A]">Project Settings</div>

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

            {/* Progressive Disclosure: Advanced Settings */}
            <div className="border-t border-slate-200 pt-2">
              <button
                onClick={() => setShowAdvancedSettings((v) => !v)}
                className="flex items-center gap-1 font-semibold text-slate-600 hover:text-[#0B2A4A]"
              >
                {showAdvancedSettings ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                Advanced Settings
              </button>
              {showAdvancedSettings && (
                <div className="mt-2 space-y-2 pl-2 border-l-2 border-slate-200">
                  <label className="flex items-center justify-between">
                    <span>Lock Camera Across Steps</span>
                    <input
                      type="checkbox"
                      checked={result.settings.lock_camera}
                      onChange={(e) => updateSettings({ lock_camera: e.target.checked })}
                    />
                  </label>
                  <label className="flex items-center justify-between">
                    <span>Contact Tolerance (mm)</span>
                    <input
                      type="number"
                      min={0.2}
                      max={20}
                      step={0.5}
                      value={result.settings.tolerance_mm}
                      onChange={(e) =>
                        updateSettings({ tolerance_mm: Math.max(0.2, parseFloat(e.target.value) || 2.0) })
                      }
                      className="border border-slate-300 rounded px-2 py-1 w-20"
                    />
                  </label>
                  <label className="flex items-center justify-between">
                    <span>Max Parts Per Step</span>
                    <input
                      type="number"
                      min={1}
                      max={30}
                      value={result.settings.max_parts_per_step}
                      onChange={(e) =>
                        updateSettings({ max_parts_per_step: Math.max(1, parseInt(e.target.value, 10) || 8) })
                      }
                      className="border border-slate-300 rounded px-2 py-1 w-20"
                    />
                  </label>
                  <button
                    onClick={handleRecomputeDirections}
                    className="w-full py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-semibold text-[#0B2A4A]"
                  >
                    Recompute Auto Directions (preserve overrides)
                  </button>
                </div>
              )}
            </div>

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
              <span className="font-bold text-sm text-[#0B2A4A]">BOM Enrichment (Material / Finish / Vendor / Make-Buy)</span>
              <button onClick={() => setShowBomMetaModal(false)} className="text-slate-400 hover:text-slate-700">
                <X size={16} />
              </button>
            </div>
            <div className="flex-1 overflow-auto border border-slate-200 rounded">
              <table className="w-full text-left border-collapse text-[11px]">
                <thead className="bg-slate-100 sticky top-0 text-[#0B2A4A]">
                  <tr>
                    <th className="p-1.5 border-b">Part No.</th>
                    <th className="p-1.5 border-b">Material</th>
                    <th className="p-1.5 border-b">Finish</th>
                    <th className="p-1.5 border-b">Vendor</th>
                    <th className="p-1.5 border-b">Source</th>
                  </tr>
                </thead>
                <tbody>
                  {result.top_level_bom.map((b) => {
                    const pm: PartMeta = (result.settings.part_metadata ?? {})[b.part_no] ?? {};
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

      <GlobalLoadingIndicator tasks={globalLoadingTasks} onCancelJob={(jobId) => void cancelGlobalJob(jobId)} />
    </div>
  );
}

export default App;
