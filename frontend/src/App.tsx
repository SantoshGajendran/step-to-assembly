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
} from 'lucide-react';
import { CadViewer, BuildPlaybackState, RecordViewState } from './components/CadViewer';
import { AssemblyTree } from './components/AssemblyTree';
import { SubassemblyPanel } from './components/SubassemblyPanel';
import { StepTimeline } from './components/StepTimeline';
import { StepListEditor, type WhyOrderData } from './components/StepEditorPanel';
import { StepSettingsPanel } from './components/StepSettingsPanel';
import { ExportPdfModal } from './components/ExportPdfModal';
import { HolderGraphPanel, type HolderGraphData } from './components/HolderGraphPanel';
import {
  computeModelDiagonal,
  copyStepConfigFields,
  ensureStepIds,
  findStepById,
  findStepIndexById,
  updateStepById,
  type CopyCategory,
} from './utils/stepStore';
import { BaseSuggestion, RecordSequencePanel, SelectionLevel } from './components/RecordSequencePanel';
import { BuildPlaybackBar, PlaybackOverlays } from './components/BuildPlaybackBar';
import { ComponentsFinderPanel } from './components/ComponentsFinderPanel';
import { PartPreviewPanel } from './components/PartPreviewPanel';
import { ProjectsDashboard } from './components/ProjectsDashboard';
import { StepBoardPanel } from './components/StepBoardPanel';
import type { BoardHistoryEntry } from './utils/stepBoardEngine';
import {
  NewFromStepModal,
  OpenProjectModal,
  RecentProjectItem,
  RelinkStepModal,
  SaveProjectModal,
  UnsavedPromptModal,
} from './components/ProjectFileModals';
import type { ComponentEntry } from './utils/componentIndex';
import type { AssemblyNode, AssemblyStep, CameraState, ImportResult, JobStatus, ProjectSettings, StepPart, SubassemblySpec } from './types';

export function App() {
  const [job, setJob] = useState<JobStatus | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [tab, setTab] = useState<'steps' | 'subs' | 'tree' | 'holders'>('steps');
  const [holderGraph, setHolderGraph] = useState<HolderGraphData | null>(null);
  const [holderSelectedUnitId, setHolderSelectedUnitId] = useState<string | null>(null);
  const [holderHighlightIds, setHolderHighlightIds] = useState<string[]>([]);
  const [whyOrder, setWhyOrder] = useState<WhyOrderData | null>(null);
  const [activeSub, setActiveSub] = useState<SubassemblySpec | null>(null);
  const [activeStepId, setActiveStepId] = useState<string | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [prevMode, setPrevMode] = useState<'grey' | 'transparent' | 'hidden'>('grey');
  const [explodeFactor, setExplodeFactor] = useState(0.85);
  const cameraBridgeRef = useRef<{ getCamera: () => CameraState | null } | null>(null);
  const [stepEditUndo, setStepEditUndo] = useState<AssemblyStep[][]>([]);
  const [stepEditRedo, setStepEditRedo] = useState<AssemblyStep[][]>([]);
  const [exportInitialStepId, setExportInitialStepId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);

  // W1: .asmproj project file state
  const [asmprojPath, setAsmprojPath] = useState<string | null>(null);
  const [asmprojId, setAsmprojId] = useState<string | null>(null);
  const [asmprojName, setAsmprojName] = useState<string>('Untitled');
  const [asmprojCreatedAt, setAsmprojCreatedAt] = useState<string | null>(null);
  const [asmprojSaveCount, setAsmprojSaveCount] = useState<number>(0);
  const [asmprojEmbedStep, setAsmprojEmbedStep] = useState<boolean>(true);
  const [asmprojReadOnly, setAsmprojReadOnly] = useState<boolean>(false);
  const [defaultProjectsDir, setDefaultProjectsDir] = useState<string>('projects');
  const [recentProjects, setRecentProjects] = useState<RecentProjectItem[]>([]);
  const [recoveryItems, setRecoveryItems] = useState<
    Array<{ recovery_path: string; project_id: string; name: string; modified_at: string; source_filename: string }>
  >([]);
  const [showFileMenu, setShowFileMenu] = useState(false);
  const [showNewFromStep, setShowNewFromStep] = useState(false);
  const [showDashboard, setShowDashboard] = useState(false);
  const [showStepBoard, setShowStepBoard] = useState(false);
  const [boardHistoryPast, setBoardHistoryPast] = useState<BoardHistoryEntry[]>([]);
  const [boardHistoryFuture, setBoardHistoryFuture] = useState<BoardHistoryEntry[]>([]);
  const [saveModalMode, setSaveModalMode] = useState<'save_as' | 'save_copy' | null>(null);
  const [showOpenModal, setShowOpenModal] = useState(false);
  const [pendingAction, setPendingAction] = useState<(() => void) | null>(null);
  const [relinkPrompt, setRelinkPrompt] = useState<{
    filePath: string;
    expectedFilename: string;
    hashMismatch?: { expected: string; actual: string; relinkedPath: string; diff: any } | null;
  } | null>(null);
  const [projectNotice, setProjectNotice] = useState<string | null>(null);

  // C1: Click-to-sequence recording state
  const [recordMode, setRecordMode] = useState(false);
  const [recordedSteps, setRecordedSteps] = useState<AssemblyStep[]>([]);
  // P1-P3: Component finder selection/hover/preview state
  const [selectedFinderUnitIds, setSelectedFinderUnitIds] = useState<Set<string>>(new Set());
  const [hoveredFinderUnitId, setHoveredFinderUnitId] = useState<string | null>(null);
  const [searchMatchLeafIds, setSearchMatchLeafIds] = useState<Set<string> | null>(null);
  const [showOnlySearchResults, setShowOnlySearchResults] = useState(false);
  const [dimNonSelected, setDimNonSelected] = useState(false);
  const [autoFrameSelected, setAutoFrameSelected] = useState(false);
  const [focusSignal, setFocusSignal] = useState(0);
  const [previewState, setPreviewState] = useState<{
    entry: ComponentEntry;
    results: ComponentEntry[];
    pinned: boolean;
  } | null>(null);
  const [recStepIdx, setRecStepIdx] = useState(0);
  const [undoStack, setUndoStack] = useState<AssemblyStep[][]>([]);
  const [redoStack, setRedoStack] = useState<AssemblyStep[][]>([]);
  const [selectionLevel, setSelectionLevel] = useState<SelectionLevel>('part');
  const [showGhosts, setShowGhosts] = useState(true);
  const [xrayMode, setXrayMode] = useState(false);
  const [hiddenLeafIds, setHiddenLeafIds] = useState<Set<string>>(new Set());
  const [isolatedLeafIds, setIsolatedLeafIds] = useState<Set<string> | null>(null);
  const [justAddedUnitIds, setJustAddedUnitIds] = useState<Set<string>>(new Set());
  const [selectedSeqUnitId, setSelectedSeqUnitId] = useState<string | null>(null);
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

  const pollJob = async (jobId: string) => {
    while (true) {
      const res = await fetch(`/api/jobs/${jobId}`);
      const data: JobStatus = await res.json();
      setJob(data);
      if (data.status === 'done' && data.result) {
        const normalizedSteps = ensureStepIds(data.result.steps, data.result.settings);
        const normalizedRec = data.result.recorded_sequence
          ? ensureStepIds(data.result.recorded_sequence.steps, data.result.settings)
          : [];
        const normalizedResult: ImportResult = {
          ...data.result,
          steps: normalizedSteps,
          recorded_sequence: data.result.recorded_sequence
            ? { ...data.result.recorded_sequence, steps: normalizedRec }
            : null,
        };
        setResult(normalizedResult);
        setActiveSub(null);
        setDirty(false);
        setRecordedSteps(normalizedRec);
        setStepEditUndo([]);
        setStepEditRedo([]);
        setUndoStack([]);
        setRedoStack([]);
        setJustAddedUnitIds(new Set());
        setHiddenLeafIds(new Set());
        setIsolatedLeafIds(null);
        fetch(`/api/project/${data.result.file_hash}/base-suggestion`)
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
        const activeSrc = normalizedRec.length > 0 ? normalizedRec : normalizedSteps;
        if (stepParam) {
          const idx = Math.max(0, Math.min(activeSrc.length - 1, parseInt(stepParam, 10) - 1));
          if (!Number.isNaN(idx)) setActiveStepId(activeSrc[idx]?.step_id ?? null);
        } else {
          setActiveStepId(null);
        }
        break;
      }
      if (data.status === 'error') break;
      await new Promise((r) => setTimeout(r, 300));
    }
  };

  const loadSample = async () => {
    const res = await fetch('/api/import-sample', { method: 'POST' });
    const data: JobStatus = await res.json();
    setJob(data);
    pollJob(data.job_id);
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const data: JobStatus = await res.json();
    setJob(data);
    pollJob(data.job_id);
  };

  const updateSteps = (nextSteps: AssemblyStep[]) => {
    if (!result) return;
    const renumbered = ensureStepIds(nextSteps, result.settings);
    setResult({ ...result, steps: renumbered });
    setDirty(true);
    setSaveMsg(null);
  };

  const updateSettings = (patch: Partial<ProjectSettings>) => {
    if (!result) return;
    setResult({ ...result, settings: { ...result.settings, ...patch } });
    setDirty(true);
    setSaveMsg(null);
  };

  const buildRecPayload = () => {
    const baseUnit = recordedSteps[0]?.parts[0];
    return recordedSteps.length > 0 || result?.recorded_sequence
      ? {
          steps: recordedSteps.map((s, i) => ({ ...s, step_number: i + 1 })),
          base_unit_id: baseUnit?.unit_id ?? null,
          base_instance_path: baseUnit?.instance_path ?? null,
          updated_at: new Date().toISOString(),
        }
      : null;
  };

  const refreshRecentAndRecovery = async () => {
    try {
      const [r1, r2, r3] = await Promise.all([
        fetch('/api/asmproj/defaults'),
        fetch('/api/asmproj/recent'),
        fetch('/api/asmproj/recovery'),
      ]);
      if (r1.ok) {
        const d = await r1.json();
        if (d.projects_dir) setDefaultProjectsDir(d.projects_dir);
      }
      if (r2.ok) setRecentProjects(await r2.json());
      if (r3.ok) setRecoveryItems(await r3.json());
    } catch {
      // ignore offline startup checks
    }
  };

  useEffect(() => {
    refreshRecentAndRecovery();
  }, []);

  const saveAsmprojFile = async (opts: {
    mode: 'save' | 'save_as' | 'save_copy';
    name?: string;
    targetPath?: string | null;
    embedStep?: boolean;
    description?: string;
  }) => {
    if (!result) return;
    const res = await fetch('/api/asmproj/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        file_hash: result.file_hash,
        target_path: opts.targetPath ?? asmprojPath,
        project_id: asmprojId,
        name: opts.name ?? asmprojName ?? result.assembly_name,
        description: opts.description ?? '',
        embed_step: opts.embedStep ?? asmprojEmbedStep,
        save_mode: opts.mode,
        steps: result.steps,
        recorded_sequence: buildRecPayload(),
        locks: (recordedSteps.length > 0 ? recordedSteps : result.steps)
          .filter((s) => s.locked)
          .map((s) => String(s.step_number)),
        settings: result.settings,
        user_data: {
          board_history: boardHistoryPast.slice(-50).map((h) => ({
            label: h.label,
            timestamp: h.timestamp,
          })),
        },
        ui_state: {
          selected_step: activeStepIdx >= 0 ? activeStepIdx : null,
          selected_step_id: activeStepId,
          panel_layout: { tab, recordMode, buildPlaybackMode },
        },
        created_at: asmprojCreatedAt,
        save_count: asmprojSaveCount,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      setProjectNotice(err.detail || 'Save failed');
      return;
    }
    const data = await res.json();
    if (opts.mode !== 'save_copy') {
      setAsmprojPath(data.file_path);
      setAsmprojId(data.manifest.project_id);
      setAsmprojName(data.manifest.name);
      setAsmprojCreatedAt(data.manifest.created_at);
      setAsmprojSaveCount(data.manifest.save_count);
      setAsmprojEmbedStep(data.manifest.source_model.embed_mode === 'embedded');
      setAsmprojReadOnly(false);
      setDirty(false);
    }
    setSaveMsg(opts.mode === 'save_copy' ? 'Copy saved' : 'Saved');
    refreshRecentAndRecovery();
  };

  const openAsmprojPath = async (
    filePath: string,
    opts: { readOnly?: boolean; useBackup?: boolean; relinkStepPath?: string; treatAsUpdated?: boolean } = {}
  ) => {
    const res = await fetch('/api/asmproj/open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        file_path: filePath,
        read_only: !!opts.readOnly,
        use_backup: !!opts.useBackup,
        relink_step_path: opts.relinkStepPath ?? null,
        treat_as_updated: !!opts.treatAsUpdated,
      }),
    });
    if (!res.ok) {
      const txt = await res.text();
      setProjectNotice(`Open failed: ${txt}`);
      return;
    }
    const data = await res.json();
    if (data.lock_conflict) {
      if (
        window.confirm(
          `Project is open in another window (PID ${data.lock_conflict.pid}). Open as Read-Only?`
        )
      ) {
        openAsmprojPath(filePath, { ...opts, readOnly: true });
      }
      return;
    }
    if (data.relink_required) {
      setRelinkPrompt({ filePath, expectedFilename: data.expected_filename });
      return;
    }
    if (data.hash_mismatch) {
      setRelinkPrompt({
        filePath,
        expectedFilename: data.manifest?.source_model?.filename ?? '',
        hashMismatch: {
          expected: data.expected_sha256,
          actual: data.actual_sha256,
          relinkedPath: data.relinked_path,
          diff: data.model_diff,
        },
      });
      return;
    }

    const normSteps = ensureStepIds(data.result.steps, data.result.settings);
    const normRec = data.result.recorded_sequence
      ? ensureStepIds(data.result.recorded_sequence.steps, data.result.settings)
      : [];
    const loadedResult: ImportResult = {
      ...data.result,
      steps: normSteps,
      recorded_sequence: data.result.recorded_sequence
        ? { ...data.result.recorded_sequence, steps: normRec }
        : null,
    };
    setResult(loadedResult);
    setRecordedSteps(normRec);
    setStepEditUndo([]);
    setStepEditRedo([]);
    const savedHist = data.payload?.user_data?.board_history;
    if (Array.isArray(savedHist)) {
      setBoardHistoryPast(
        savedHist.map((h: any, i: number) => ({
          id: `restored_${i}`,
          label: String(h.label || 'Board edit'),
          timestamp: String(h.timestamp || data.manifest.modified_at),
          steps: loadedResult.recorded_sequence?.steps ?? loadedResult.steps,
        }))
      );
    } else {
      setBoardHistoryPast([]);
    }
    setBoardHistoryFuture([]);
    setAsmprojPath(data.file_path);
    setAsmprojId(data.manifest.project_id);
    setAsmprojName(data.manifest.name);
    setAsmprojCreatedAt(data.manifest.created_at);
    setAsmprojSaveCount(data.manifest.save_count);
    setAsmprojEmbedStep(data.manifest.source_model.embed_mode === 'embedded');
    setAsmprojReadOnly(!!data.read_only);
    setDirty(false);
    setShowOpenModal(false);
    setShowDashboard(false);
    setRelinkPrompt(null);
    const activeSrcForOpen = normRec.length > 0 ? normRec : normSteps;
    if (data.ui_state?.selected_step_id) {
      setActiveStepId(data.ui_state.selected_step_id);
    } else if (data.ui_state?.selected_step !== null && data.ui_state?.selected_step !== undefined) {
      setActiveStepId(activeSrcForOpen[data.ui_state.selected_step]?.step_id ?? null);
    } else {
      setActiveStepId(null);
    }
    if (data.newer_version_warning) {
      setProjectNotice('Opened read-only: created by a newer app version.');
    } else if (data.migrated_from_version) {
      setProjectNotice(`Migrated from format v${data.migrated_from_version}.`);
    } else {
      setProjectNotice(null);
    }
    refreshRecentAndRecovery();
  };

  const guardUnsaved = (action: () => void) => {
    if (dirty && result && !asmprojReadOnly) {
      setPendingAction(() => action);
    } else {
      action();
    }
  };

  const closeActiveProject = async () => {
    if (asmprojPath) {
      await fetch('/api/asmproj/close', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file_path: asmprojPath }),
      }).catch(() => {});
    }
    setResult(null);
    setRecordedSteps([]);
    setAsmprojPath(null);
    setAsmprojId(null);
    setAsmprojName('Untitled');
    setAsmprojReadOnly(false);
    setDirty(false);
    setRecordMode(false);
    setBuildPlaybackMode(false);
  };

  const saveProject = async () => {
    if (!result) return;
    if (asmprojReadOnly) {
      setSaveModalMode('save_as');
      return;
    }
    const recPayload = buildRecPayload();
    const res = await fetch(`/api/project/${result.file_hash}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        file_hash: result.file_hash,
        filename: result.filename,
        steps: result.steps,
        recorded_sequence: recPayload,
        settings: result.settings,
      }),
    });
    if (res.ok) {
      const updated: ImportResult = await res.json();
      setResult(updated);
      if (asmprojPath) {
        await saveAsmprojFile({ mode: 'save' });
      } else {
        setDirty(false);
        setSaveMsg('Saved');
      }
    }
  };

  // W1: Keyboard shortcuts (Ctrl+S, Ctrl+Shift+S, Ctrl+O) + beforeunload guard + autosave timer
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        if (!result) return;
        if (e.shiftKey || !asmprojPath) setSaveModalMode('save_as');
        else saveProject();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
        e.preventDefault();
        setShowOpenModal(true);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'e') {
        e.preventDefault();
        if (!result) return;
        setExportInitialStepId(activeStepId);
        setShowExportModal(true);
      } else if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
        if (!result) return;
        const src = recordedSteps.length > 0 ? recordedSteps : result.steps;
        if (src.length === 0) return;
        e.preventDefault();
        const curIdx = findStepIndexById(src, activeStepId);
        const nextIdx =
          e.key === 'ArrowRight'
            ? Math.min(src.length - 1, curIdx + 1)
            : Math.max(0, curIdx - 1);
        setActiveStepId(src[nextIdx]?.step_id ?? null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  useEffect(() => {
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (dirty) {
        e.preventDefault();
        e.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty]);

  useEffect(() => {
    if (!result || !dirty) return;
    const intervalMs = Math.max(10, result.settings.autosave_interval_sec ?? 30) * 1000;
    const t = window.setInterval(() => {
      fetch('/api/asmproj/autosave', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          file_hash: result.file_hash,
          project_id: asmprojId,
          name: asmprojName || result.assembly_name,
          steps: result.steps,
          recorded_sequence: buildRecPayload(),
          settings: result.settings,
          ui_state: {
            selected_step: activeStepId
              ? findStepIndexById(recordedSteps.length > 0 ? recordedSteps : result.steps, activeStepId)
              : null,
            selected_step_id: activeStepId,
          },
        }),
      }).catch(() => {});
    }, intervalMs);
    return () => clearInterval(t);
  }, [result, dirty, asmprojId, asmprojName, recordedSteps, activeStepId]);

  const resetProject = async () => {
    if (!result) return;
    const res = await fetch(`/api/project/${result.file_hash}/reset`, { method: 'POST' });
    if (res.ok) {
      const updated: ImportResult = await res.json();
      setResult(updated);
      setDirty(false);
      setSaveMsg('Reset');
    }
  };

  useEffect(() => {
    if (!result?.file_hash) {
      setWhyOrder(null);
      return;
    }
    fetch(`/api/project/${result.file_hash}/why-order`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d) setWhyOrder(d);
      })
      .catch(() => {});
  }, [result?.file_hash]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('autoload') === '1') {
      loadSample();
    }
  }, []);

  useEffect(() => {
    if (!isPlaying || !result) return;
    const src = recordedSteps.length > 0 ? recordedSteps : result.steps;
    if (src.length === 0) return;
    const timer = setInterval(() => {
      setActiveStepId((prevId) => {
        const curIdx = findStepIndexById(src, prevId);
        if (curIdx < 0) return src[0]?.step_id ?? null;
        if (curIdx + 1 >= src.length) {
          setIsPlaying(false);
          return prevId;
        }
        return src[curIdx + 1]?.step_id ?? prevId;
      });
    }, 1800);
    return () => clearInterval(timer);
  }, [isPlaying, result, recordedSteps]);

  const activeSteps = useMemo(() => {
    if (!result) return [];
    return recordedSteps.length > 0 ? recordedSteps : result.steps;
  }, [result, recordedSteps]);

  const activeStepIdx = useMemo(
    () => findStepIndexById(activeSteps, activeStepId),
    [activeSteps, activeStepId]
  );

  const activeStep = useMemo(
    () => findStepById(activeSteps, activeStepId),
    [activeSteps, activeStepId]
  );

  const previousLeafIds = useMemo(() => {
    const ids = new Set<string>();
    if (!result || activeStepIdx < 0) return ids;
    for (let i = 0; i < activeStepIdx && i < activeSteps.length; i++) {
      for (const sp of activeSteps[i].parts) {
        for (const lid of sp.leaf_ids) ids.add(lid);
      }
    }
    return ids;
  }, [result, activeSteps, activeStepIdx]);

  const baseLeafIds = useMemo(() => {
    const ids = new Set<string>();
    if (activeSteps.length === 0) return ids;
    for (const sp of activeSteps[0].parts) {
      for (const lid of sp.leaf_ids) ids.add(lid);
    }
    return ids;
  }, [activeSteps]);

  const modelDiagonal = useMemo(
    () => computeModelDiagonal(result?.tree),
    [result?.tree]
  );

  // C1: Map leaves -> top-level units & default StepPart metadata
  const { leafToUnit, defaultPartByUnitId } = useMemo(() => {
    const l2u = new Map<string, AssemblyNode>();
    const dp = new Map<string, StepPart>();
    if (!result) return { leafToUnit: l2u, defaultPartByUnitId: dp };
    const walkLeaves = (node: AssemblyNode, topUnit: AssemblyNode) => {
      if (node.node_type === 'part') l2u.set(node.id, topUnit);
      for (const c of node.children) walkLeaves(c, topUnit);
    };
    for (const u of result.tree.children) walkLeaves(u, u);
    for (const st of result.steps) {
      for (const sp of st.parts) dp.set(sp.unit_id, sp);
    }
    return { leafToUnit: l2u, defaultPartByUnitId: dp };
  }, [result]);

  const pushRecordedSteps = (next: AssemblyStep[]) => {
    setUndoStack((prev) => [...prev.slice(-29), recordedSteps]);
    setRedoStack([]);
    setRecordedSteps(next.map((s, i) => ({ ...s, step_number: i + 1 })));
    setDirty(true);
    setSaveMsg(null);
  };

  const makeStepPartForUnit = (u: AssemblyNode): StepPart => {
    const existing = defaultPartByUnitId.get(u.id);
    if (existing) {
      const rdir: [number, number, number] =
        existing.remove_dir[1] < -0.25
          ? [existing.remove_dir[0], Math.abs(existing.remove_dir[1]), existing.remove_dir[2]]
          : existing.remove_dir;
      return { ...existing, remove_dir: rdir, suggested: false };
    }
    const leafIds: string[] = [];
    const gather = (n: AssemblyNode) => {
      if (n.node_type === 'part') leafIds.push(n.id);
      for (const c of n.children) gather(c);
    };
    gather(u);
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
      explode_dist: 300,
      collision_checked: false,
      collision_free: true,
      suggested: false,
    };
  };

  const addUnitsToRecorded = (unitsToAdd: AssemblyNode[], targetStepIdx?: number, insertAt?: number) => {
    if (unitsToAdd.length === 0) return;
    const already = new Set(recordedSteps.flatMap((s) => s.parts.map((p) => p.unit_id)));
    const fresh = unitsToAdd.filter((u) => !already.has(u.id));
    if (fresh.length === 0) return;

    const next = recordedSteps.map((s) => ({ ...s, parts: [...s.parts] }));
    const sIdx = targetStepIdx ?? recStepIdx;
    if (next.length === 0) {
      next.push({
        step_number: 1,
        title: 'Step 1 - Base frame',
        notes: 'Recorded sequence step 1.',
        bom: [],
        parts: [],
      });
      setRecStepIdx(0);
    }
    const clampedIdx = Math.max(0, Math.min(next.length - 1, sIdx));
    const newParts = fresh.map(makeStepPartForUnit);
    if (insertAt !== undefined) {
      next[clampedIdx].parts.splice(insertAt, 0, ...newParts);
    } else {
      next[clampedIdx].parts.push(...newParts);
    }
    setJustAddedUnitIds(new Set(fresh.map((u) => u.id)));
    setSelectedSeqUnitId(fresh[0].id);
    pushRecordedSteps(next);
  };

  const handleAddUnitsFromFinder = (
    unitIds: string[],
    mode: 'end' | 'insert_after' | 'current_step',
    allowMove = false
  ) => {
    if (!result || unitIds.length === 0) return;
    const unitMap = new Map(result.tree.children.map((u) => [u.id, u]));
    const unitsToAdd = unitIds.map((id) => unitMap.get(id)).filter((u): u is AssemblyNode => !!u);
    if (unitsToAdd.length === 0) return;

    const idSet = new Set(unitsToAdd.map((u) => u.id));
    let baseSteps = recordedSteps.map((s) => ({ ...s, parts: [...s.parts] }));
    if (allowMove) {
      baseSteps = baseSteps
        .map((s) => ({ ...s, parts: s.parts.filter((p) => !idSet.has(p.unit_id)) }))
        .filter((s) => s.parts.length > 0);
    } else {
      const already = new Set(baseSteps.flatMap((s) => s.parts.map((p) => p.unit_id)));
      const filtered = unitsToAdd.filter((u) => !already.has(u.id));
      if (filtered.length === 0) return;
      unitsToAdd.splice(0, unitsToAdd.length, ...filtered);
    }

    if (baseSteps.length === 0) {
      baseSteps.push({
        step_number: 1,
        title: 'Step 1 - Base frame',
        notes: 'Recorded sequence step 1.',
        bom: [],
        parts: [],
      });
      setRecStepIdx(0);
    }

    let targetIdx = Math.max(0, Math.min(baseSteps.length - 1, recStepIdx));
    let insertAt: number | undefined;
    if (mode === 'end') {
      targetIdx = baseSteps.length - 1;
    } else if (mode === 'insert_after' && selectedSeqUnitId) {
      for (let i = 0; i < baseSteps.length; i++) {
        const pIdx = baseSteps[i].parts.findIndex((p) => p.unit_id === selectedSeqUnitId);
        if (pIdx >= 0) {
          targetIdx = i;
          insertAt = pIdx + 1;
          break;
        }
      }
    }

    const newParts = unitsToAdd.map(makeStepPartForUnit);
    if (insertAt !== undefined) {
      baseSteps[targetIdx].parts.splice(insertAt, 0, ...newParts);
    } else {
      baseSteps[targetIdx].parts.push(...newParts);
    }
    setJustAddedUnitIds(new Set(unitsToAdd.map((u) => u.id)));
    setSelectedSeqUnitId(unitsToAdd[0].id);
    pushRecordedSteps(baseSteps);
  };

  const playbackSteps = useMemo(() => {
    if (!result) return [];
    return recordedSteps.length > 0 ? recordedSteps : result.steps;
  }, [result, recordedSteps]);

  const unsequencedWarningCount = useMemo(() => {
    if (!result || recordedSteps.length === 0) return 0;
    const seqIds = new Set(recordedSteps.flatMap((s) => s.parts.map((p) => p.unit_id)));
    return Math.max(0, result.tree.children.length - seqIds.size);
  }, [result, recordedSteps]);

  const { totalPlaybackParts, stepBoundaries } = useMemo(() => {
    const bounds: number[] = [];
    let acc = 0;
    for (const s of playbackSteps) {
      bounds.push(acc);
      acc += s.parts.length;
    }
    return { totalPlaybackParts: acc, stepBoundaries: bounds };
  }, [playbackSteps]);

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
  }, [buildPlaybackMode, buildPlaying, buildSpeed, buildLoop, buildModeType, maxBuildCursor]);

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
    }),
    [buildPlaybackMode, buildModeType, buildCursor, playbackSteps, buildPlaying, buildOverlays]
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
    const selLeafIds = new Set<string>();
    if (result && selectedFinderUnitIds.size > 0) {
      const unitMap = new Map(result.tree.children.map((u) => [u.id, u]));
      for (const uid of selectedFinderUnitIds) {
        const u = unitMap.get(uid);
        if (u) {
          for (const lid of makeStepPartForUnit(u).leaf_ids) selLeafIds.add(lid);
        }
      }
    }
    const hovLeafIds = new Set<string>();
    if (result && hoveredFinderUnitId) {
      const u = result.tree.children.find((c) => c.id === hoveredFinderUnitId);
      if (u) {
        for (const lid of makeStepPartForUnit(u).leaf_ids) hovLeafIds.add(lid);
      }
    }
    return {
      enabled: recordMode,
      sequencedLeafIds: seqLeaf,
      justAddedLeafIds: justLeaf,
      selectedLeafIds: selLeafIds,
      hoveredLeafIds: hovLeafIds,
      searchMatchLeafIds,
      showOnlySearchResults,
      dimNonSelected,
      autoFrameSelected,
      focusSignal,
      hiddenLeafIds,
      isolatedLeafIds,
      showGhosts,
      xrayMode,
      onToggleShowOnlySearch: () => setShowOnlySearchResults((v) => !v),
      onToggleDimOthers: () => setDimNonSelected((v) => !v),
      onToggleAutoFrame: () => setAutoFrameSelected((v) => !v),
      onIsolateSelected: () => {
        if (selLeafIds.size > 0) setIsolatedLeafIds(new Set(selLeafIds));
      },
      onRecordClick: (leafId: string) => {
        if (!result) return;
        const unit = leafToUnit.get(leafId);
        if (!unit) return;
        setSelectedFinderUnitIds(new Set([unit.id]));
        setSelectedId(leafId);
        const already = new Set(recordedSteps.flatMap((s) => s.parts.map((p) => p.unit_id)));
        if (already.has(unit.id)) {
          setSelectedSeqUnitId(unit.id);
          return;
        }
        if (selectionLevel === 'identical') {
          const matches = result.tree.children.filter(
            (u) => u.part_no === unit.part_no && !already.has(u.id)
          );
          addUnitsToRecorded(matches);
        } else {
          addUnitsToRecorded([unit]);
        }
      },
      onBoxSelectLeafIds: (leafIds: string[]) => {
        const seen = new Set<string>();
        const units: AssemblyNode[] = [];
        for (const lid of leafIds) {
          const u = leafToUnit.get(lid);
          if (u && !seen.has(u.id)) {
            seen.add(u.id);
            units.push(u);
          }
        }
        addUnitsToRecorded(units);
      },
    };
  }, [
    recordMode,
    recordedSteps,
    justAddedUnitIds,
    hiddenLeafIds,
    isolatedLeafIds,
    showGhosts,
    xrayMode,
    result,
    leafToUnit,
    selectionLevel,
    recStepIdx,
    selectedFinderUnitIds,
    hoveredFinderUnitId,
    searchMatchLeafIds,
    showOnlySearchResults,
    dimNonSelected,
    autoFrameSelected,
    focusSignal,
  ]);

  return (
    <div className="h-screen w-screen flex flex-col overflow-hidden bg-slate-50">
      <header className="h-12 bg-[#0B2A4A] text-white px-4 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-3">
          <span className="font-bold text-sm tracking-wide">STEP-to-Assembly</span>
          <button
            type="button"
            onClick={() => setShowDashboard((d) => !d)}
            className={`px-2.5 py-1 rounded text-xs font-semibold cursor-pointer ${
              !result || showDashboard
                ? 'bg-[#3F7CCB] text-white'
                : 'bg-white/15 hover:bg-white/25 text-white'
            }`}
          >
            Projects
          </button>
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowFileMenu((v) => !v)}
              className="px-2.5 py-1 rounded bg-white/15 hover:bg-white/25 text-xs font-semibold cursor-pointer"
            >
              File ▾
            </button>
            {showFileMenu && (
              <div
                onMouseLeave={() => setShowFileMenu(false)}
                className="absolute left-0 top-8 z-50 w-56 bg-white text-slate-800 rounded-lg shadow-xl border border-slate-200 py-1 text-xs"
              >
                <button
                  type="button"
                  onClick={() => {
                    setShowFileMenu(false);
                    guardUnsaved(() => setShowNewFromStep(true));
                  }}
                  className="w-full text-left px-3 py-1.5 hover:bg-slate-100 font-semibold text-[#0B2A4A]"
                >
                  New Project from STEP...
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowFileMenu(false);
                    guardUnsaved(() => setShowOpenModal(true));
                  }}
                  className="w-full text-left px-3 py-1.5 hover:bg-slate-100 flex justify-between"
                >
                  <span>Open Project...</span>
                  <span className="text-slate-400">Ctrl+O</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowFileMenu(false);
                    refreshRecentAndRecovery();
                    guardUnsaved(() => setShowOpenModal(true));
                  }}
                  className="w-full text-left px-3 py-1.5 hover:bg-slate-100"
                >
                  Open Recent ({recentProjects.length})
                </button>
                {result && (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setShowFileMenu(false);
                        if (asmprojPath && !asmprojReadOnly) saveProject();
                        else setSaveModalMode('save_as');
                      }}
                      className="w-full text-left px-3 py-1.5 hover:bg-slate-100 flex justify-between"
                    >
                      <span>Save</span>
                      <span className="text-slate-400">Ctrl+S</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setShowFileMenu(false);
                        setSaveModalMode('save_as');
                      }}
                      className="w-full text-left px-3 py-1.5 hover:bg-slate-100 flex justify-between"
                    >
                      <span>Save As...</span>
                      <span className="text-slate-400">Ctrl+Shift+S</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setShowFileMenu(false);
                        setSaveModalMode('save_copy');
                      }}
                      className="w-full text-left px-3 py-1.5 hover:bg-slate-100"
                    >
                      Save a Copy...
                    </button>
                    {asmprojPath && (
                      <a
                        href={`/api/asmproj/export-bundle?file_path=${encodeURIComponent(asmprojPath)}`}
                        onClick={() => setShowFileMenu(false)}
                        className="block px-3 py-1.5 hover:bg-slate-100"
                      >
                        Export Project Bundle
                      </a>
                    )}
                    <button
                      type="button"
                      disabled={!activeStepId}
                      onClick={() => {
                        setShowFileMenu(false);
                        setExportInitialStepId(activeStepId);
                        setShowExportModal(true);
                      }}
                      className="w-full text-left px-3 py-1.5 hover:bg-slate-100 disabled:opacity-40"
                    >
                      Export This Step to PDF...
                    </button>
                    <hr className="my-1 border-slate-200" />
                    <button
                      type="button"
                      onClick={() => {
                        setShowFileMenu(false);
                        guardUnsaved(closeActiveProject);
                      }}
                      className="w-full text-left px-3 py-1.5 hover:bg-red-50 text-red-700"
                    >
                      Close Project
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
          {result && (
            <span className="text-xs px-2 py-0.5 rounded bg-white/15 text-slate-100 flex items-center gap-1.5">
              {asmprojPath ? asmprojName : result.assembly_name}
              {dirty && (
                <span
                  title="Unsaved changes"
                  data-testid="dirty-dot"
                  className="inline-block w-2 h-2 rounded-full bg-orange-400"
                />
              )}
              {asmprojReadOnly && (
                <span className="px-1 rounded bg-amber-500 text-white text-[10px] font-bold">
                  READ-ONLY
                </span>
              )}
              <span className="text-white/70">
                • {result.total_instances} parts • {playbackSteps.length} steps
              </span>
            </span>
          )}
          {saveMsg && (
            <span className="text-[11px] px-2 py-0.5 rounded bg-emerald-600 text-white font-semibold">
              {saveMsg}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {result && (
            <>
              <button
                type="button"
                onClick={() => {
                  setShowDashboard(false);
                  setShowStepBoard((b) => !b);
                }}
                className={`px-2.5 py-1.5 rounded text-xs font-semibold flex items-center gap-1 cursor-pointer ${
                  showStepBoard
                    ? 'bg-[#3F7CCB] text-white ring-2 ring-white/60'
                    : 'bg-white/15 hover:bg-white/25 text-white'
                }`}
              >
                <Layers size={13} />
                Step Board
              </button>
              <button
                onClick={() => {
                  setRecordMode((r) => {
                    const next = !r;
                    if (next) {
                      setActiveStepId(null);
                      setActiveSub(null);
                      setSelectedFinderUnitIds(new Set());
                      setSelectedSeqUnitId(null);
                      setSelectedId(null);
                      setPreviewState(null);
                    }
                    return next;
                  });
                  setBuildPlaybackMode(false);
                  setBuildPlaying(false);
                }}
                className={`px-2.5 py-1.5 rounded text-xs font-semibold flex items-center gap-1 cursor-pointer ${
                  recordMode
                    ? 'bg-[#E4572E] text-white ring-2 ring-white/60'
                    : 'bg-white/15 hover:bg-white/25 text-white'
                }`}
              >
                <CircleDot size={13} />
                {recordMode ? 'Recording...' : 'Record Sequence'}
              </button>
              <button
                onClick={() => {
                  setRecordMode(false);
                  setBuildPlaybackMode((b) => {
                    const nxt = !b;
                    if (nxt) {
                      setBuildCursor(0);
                      setBuildPlaying(false);
                    }
                    return nxt;
                  });
                }}
                className={`px-2.5 py-1.5 rounded text-xs font-semibold flex items-center gap-1 cursor-pointer ${
                  buildPlaybackMode
                    ? 'bg-emerald-600 text-white ring-2 ring-white/60'
                    : 'bg-white/15 hover:bg-white/25 text-white'
                }`}
              >
                <Clapperboard size={13} />
                {buildPlaybackMode ? 'Exit Playback' : 'Build Playback'}
              </button>
              <button
                onClick={saveProject}
                className={`px-2.5 py-1.5 rounded text-xs font-semibold flex items-center gap-1 cursor-pointer ${
                  dirty ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-white/15 hover:bg-white/25'
                }`}
              >
                <Save size={13} />
                {dirty ? 'Save Edits*' : 'Save'}
              </button>
              <button
                onClick={resetProject}
                className="px-2 py-1.5 rounded bg-white/15 hover:bg-white/25 text-xs font-semibold flex items-center gap-1 cursor-pointer"
                title="Reset sequence to auto-inferred"
              >
                <RotateCcw size={13} />
              </button>
              <button
                onClick={() => setShowSettings(true)}
                className="px-2 py-1.5 rounded bg-white/15 hover:bg-white/25 text-xs font-semibold flex items-center gap-1 cursor-pointer"
                title="Project Settings"
              >
                <Settings size={13} />
              </button>
              <button
                onClick={() => setShowExportModal(true)}
                className="px-2.5 py-1.5 rounded bg-[#E4572E] hover:bg-[#cc4a23] text-xs font-semibold flex items-center gap-1 cursor-pointer"
              >
                <FileDown size={13} />
                Export PDF
              </button>
              <a
                href={`/api/export/${result.file_hash}/pngs`}
                className="px-2.5 py-1.5 rounded bg-white/15 hover:bg-white/25 text-xs font-semibold flex items-center gap-1"
              >
                <ImageDown size={13} />
                PNGs
              </a>
              <a
                href={`/api/export/${result.file_hash}/bom.xlsx`}
                className="px-2.5 py-1.5 rounded bg-white/15 hover:bg-white/25 text-xs font-semibold flex items-center gap-1"
              >
                <FileSpreadsheet size={13} />
                BOM
              </a>
            </>
          )}
          <button
            onClick={loadSample}
            className="px-3 py-1.5 rounded bg-[#3F7CCB] hover:bg-[#356bb3] text-xs font-semibold cursor-pointer"
          >
            Load Sample
          </button>
          <label className="px-3 py-1.5 rounded bg-white/15 hover:bg-white/25 text-xs font-semibold cursor-pointer flex items-center gap-1.5">
            <Upload size={13} />
            Upload
            <input type="file" accept=".step,.stp" onChange={handleUpload} className="hidden" />
          </label>
        </div>
      </header>

      {job && job.status !== 'done' && (
        <div className="bg-blue-50 border-b border-blue-200 px-4 py-1.5 flex items-center gap-3 text-xs">
          <div className="w-48 h-2 bg-slate-200 rounded overflow-hidden">
            <div className="h-full bg-[#3F7CCB]" style={{ width: `${job.progress}%` }} />
          </div>
          <span className="font-semibold text-[#0B2A4A]">
            {job.stage} ({job.progress}%)
          </span>
        </div>
      )}

      {(!result || showDashboard) ? (
        <ProjectsDashboard
          onOpenProject={(fp, ro) => openAsmprojPath(fp, { readOnly: ro })}
          onNewFromStep={() => setShowNewFromStep(true)}
          onUploadStep={async (file) => {
            setShowDashboard(false);
            const fd = new FormData();
            fd.append('file', file);
            const res = await fetch('/api/upload', { method: 'POST', body: fd });
            const data: JobStatus = await res.json();
            setJob(data);
            pollJob(data.job_id);
          }}
          onOpenModal={() => setShowOpenModal(true)}
          onLoadSample={() => {
            setShowDashboard(false);
            loadSample();
          }}
        />
      ) : (
      <div className="flex-1 flex min-h-0">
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
              Steps ({playbackSteps.length})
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
            <button
              onClick={() => {
                setTab('holders');
                setActiveStepId(null);
                setActiveSub(null);
                if (result) {
                  fetch(`/api/project/${result.file_hash}/holder-graph`)
                    .then((r) => r.json())
                    .then((d: HolderGraphData) => setHolderGraph(d))
                    .catch(() => {});
                }
              }}
              className={`flex-1 py-2 flex items-center justify-center gap-1 border-b-2 ${
                tab === 'holders'
                  ? 'border-[#0B2A4A] text-[#0B2A4A] bg-slate-50'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              Holders
            </button>
          </div>

          <div className="flex-1 min-h-0 overflow-auto">
            {!result ? (
              <div className="p-4 text-xs text-slate-500">
                Load MD3400-1-V2.STEP or upload a STEP file to inspect and edit the 3D assembly sequence.
              </div>
            ) : recordMode ? (
              <RecordSequencePanel
                allUnits={result.tree.children}
                recordedSteps={recordedSteps}
                activeStepIdx={recStepIdx}
                selectedSeqUnitId={selectedSeqUnitId}
                selectionLevel={selectionLevel}
                showGhosts={showGhosts}
                xrayMode={xrayMode}
                canUndo={undoStack.length > 0}
                canRedo={redoStack.length > 0}
                baseSuggestion={baseSuggestion}
                matchReport={result.sequence_match_report ?? null}
                onChangeSelectionLevel={setSelectionLevel}
                onToggleGhosts={() => setShowGhosts((g) => !g)}
                onToggleXray={() => setXrayMode((x) => !x)}
                onHideSelected={() => {
                  if (!selectedSeqUnitId) return;
                  const u = result.tree.children.find((c) => c.id === selectedSeqUnitId);
                  if (!u) return;
                  const sp = makeStepPartForUnit(u);
                  setHiddenLeafIds((prev) => new Set([...prev, ...sp.leaf_ids]));
                }}
                onIsolateSelected={() => {
                  if (!selectedSeqUnitId) return;
                  const u = result.tree.children.find((c) => c.id === selectedSeqUnitId);
                  if (!u) return;
                  const sp = makeStepPartForUnit(u);
                  setIsolatedLeafIds(new Set(sp.leaf_ids));
                }}
                onUnhideAll={() => {
                  setHiddenLeafIds(new Set());
                  setIsolatedLeafIds(null);
                }}
                onUndo={() => {
                  if (undoStack.length === 0) return;
                  const prev = undoStack[undoStack.length - 1];
                  setRedoStack((r) => [...r, recordedSteps]);
                  setUndoStack((u) => u.slice(0, -1));
                  setRecordedSteps(prev);
                }}
                onRedo={() => {
                  if (redoStack.length === 0) return;
                  const nxt = redoStack[redoStack.length - 1];
                  setUndoStack((u) => [...u, recordedSteps]);
                  setRedoStack((r) => r.slice(0, -1));
                  setRecordedSteps(nxt);
                }}
                onConfirmBase={() => {
                  if (!baseSuggestion?.unit_id) return;
                  const u = result.tree.children.find((c) => c.id === baseSuggestion.unit_id);
                  if (u) addUnitsToRecorded([u], 0);
                }}
                onSelectStep={setRecStepIdx}
                onStartNewStep={() => {
                  const n = recordedSteps.length + 1;
                  const next = [
                    ...recordedSteps,
                    {
                      step_number: n,
                      title: `Step ${n} - Assembly group`,
                      notes: `Recorded sequence step ${n}.`,
                      bom: [],
                      parts: [],
                    },
                  ];
                  pushRecordedSteps(next);
                  setRecStepIdx(next.length - 1);
                }}
                onRenameStep={(idx, title) => {
                  const next = recordedSteps.map((s, i) => (i === idx ? { ...s, title } : s));
                  pushRecordedSteps(next);
                }}
                onSelectSeqPart={setSelectedSeqUnitId}
                onRemoveSeqPart={(stepIdx, unitId) => {
                  const next = recordedSteps
                    .map((s, i) =>
                      i === stepIdx ? { ...s, parts: s.parts.filter((p) => p.unit_id !== unitId) } : s
                    )
                    .filter((s) => s.parts.length > 0);
                  pushRecordedSteps(next);
                }}
                onMoveSeqPart={(fromIdx, unitId, toIdx, toIndex) => {
                  const next = recordedSteps.map((s) => ({ ...s, parts: [...s.parts] }));
                  const pIdx = next[fromIdx]?.parts.findIndex((p) => p.unit_id === unitId) ?? -1;
                  if (pIdx < 0) return;
                  const [moved] = next[fromIdx].parts.splice(pIdx, 1);
                  if (toIndex !== undefined) next[toIdx].parts.splice(toIndex, 0, moved);
                  else next[toIdx].parts.push(moved);
                  pushRecordedSteps(next.filter((s) => s.parts.length > 0));
                }}
                onInsertUnsequenced={(unitId, stepIdx, insertAt) => {
                  const u = result.tree.children.find((c) => c.id === unitId);
                  if (u) addUnitsToRecorded([u], stepIdx, insertAt);
                }}
                onUpdatePartDir={(stepIdx, unitId, dir, dist) => {
                  const next = recordedSteps.map((s, i) =>
                    i === stepIdx
                      ? {
                          ...s,
                          parts: s.parts.map((p) =>
                            p.unit_id === unitId
                              ? { ...p, remove_dir: dir, explode_dist: dist ?? p.explode_dist }
                              : p
                          ),
                        }
                      : s
                  );
                  pushRecordedSteps(next);
                }}
                onAutofillRest={async () => {
                  const alreadyIds = recordedSteps.flatMap((s) => s.parts.map((p) => p.unit_id));
                  const res = await fetch(`/api/project/${result.file_hash}/autofill`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ sequenced_unit_ids: alreadyIds }),
                  });
                  if (!res.ok) return;
                  const rem: StepPart[] = await res.json();
                  if (rem.length === 0) return;
                  const n = recordedSteps.length + 1;
                  const next = [
                    ...recordedSteps,
                    {
                      step_number: n,
                      title: `Step ${n} - Suggested remaining`,
                      notes: 'Auto-filled suggested parts; review before release.',
                      bom: [],
                      parts: rem,
                    },
                  ];
                  pushRecordedSteps(next);
                  setRecStepIdx(next.length - 1);
                }}
                onClearSequence={() => {
                  pushRecordedSteps([]);
                  setRecStepIdx(0);
                  setJustAddedUnitIds(new Set());
                }}
                onHighlightIn3D={(u) => {
                  const sp = makeStepPartForUnit(u);
                  setSelectedSeqUnitId(u.id);
                  setJustAddedUnitIds(new Set([u.id]));
                  setSelectedId(sp.leaf_ids[0] ?? null);
                }}
              />
            ) : tab === 'steps' ? (
              <StepListEditor
                steps={playbackSteps}
                activeStepId={
                  buildPlaybackMode
                    ? (playbackSteps[playbackCounterInfo?.stepIdx ?? 0]?.step_id ?? null)
                    : activeStepId
                }
                hasManualOrLocked={
                  recordedSteps.length > 0 || playbackSteps.some((s) => s.locked)
                }
                whyOrder={whyOrder}
                onRegenerateSequence={async (mode) => {
                  if (!result) return;
                  const res = await fetch(
                    `/api/project/${result.file_hash}/regenerate-sequence`,
                    {
                      method: 'POST',
                      headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({
                        mode,
                        current_steps: playbackSteps,
                      }),
                    }
                  );
                  if (!res.ok) return;
                  const updated: ImportResult = await res.json();
                  const normSteps = ensureStepIds(updated.steps, updated.settings);
                  setResult({ ...updated, steps: normSteps });
                  if (mode === 'all') setRecordedSteps([]);
                  else if (recordedSteps.length > 0) setRecordedSteps(normSteps);
                  setActiveStepId(normSteps[0]?.step_id ?? null);
                  setDirty(true);
                  fetch(`/api/project/${result.file_hash}/why-order`)
                    .then((r) => (r.ok ? r.json() : null))
                    .then((d) => {
                      if (d) setWhyOrder(d);
                    })
                    .catch(() => {});
                }}
                onJumpToPart={(unitId) => {
                  const found = playbackSteps.find((s) =>
                    s.parts.some((p) => p.unit_id === unitId)
                  );
                  if (found?.step_id) setActiveStepId(found.step_id);
                  const u = result.tree.children.find((c) => c.id === unitId);
                  if (u) setSelectedId(makeStepPartForUnit(u).leaf_ids[0] ?? null);
                }}
                onSelectStep={(stepId) => {
                  const idx = findStepIndexById(playbackSteps, stepId);
                  if (buildPlaybackMode) {
                    setBuildPlaying(false);
                    setBuildCursor(buildModeType === 'step' ? Math.max(0, idx) : stepBoundaries[idx] ?? 0);
                  } else {
                    setActiveSub(null);
                    setActiveStepId(stepId);
                  }
                }}
                onMovePart={(fromStepId, unitId, toStepId) => {
                  const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                  const fromIdx = findStepIndexById(base, fromStepId);
                  const toIdx = findStepIndexById(base, toStepId);
                  if (fromIdx < 0 || toIdx < 0) return;
                  const next = base.map((s) => ({ ...s, parts: [...s.parts] }));
                  const pIdx = next[fromIdx].parts.findIndex((p) => p.unit_id === unitId);
                  if (pIdx < 0) return;
                  const [moved] = next[fromIdx].parts.splice(pIdx, 1);
                  next[toIdx].parts.push(moved);
                  const filtered = ensureStepIds(next.filter((s) => s.parts.length > 0), result.settings);
                  if (recordedSteps.length > 0) setRecordedSteps(filtered);
                  updateSteps(filtered);
                }}
                onReorderStep={(stepId, delta) => {
                  const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                  const idx = findStepIndexById(base, stepId);
                  const target = idx + delta;
                  if (idx < 0 || target < 0 || target >= base.length) return;
                  const next = [...base];
                  [next[idx], next[target]] = [next[target], next[idx]];
                  const norm = ensureStepIds(next, result.settings);
                  if (recordedSteps.length > 0) setRecordedSteps(norm);
                  updateSteps(norm);
                  setActiveStepId(stepId);
                }}
                onSplitStep={(stepId) => {
                  const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                  const idx = findStepIndexById(base, stepId);
                  if (idx < 0) return;
                  const cur = base[idx];
                  if (cur.parts.length < 2) return;
                  const mid = Math.ceil(cur.parts.length / 2);
                  const s1 = { ...cur, parts: cur.parts.slice(0, mid) };
                  const s2 = { ...cur, step_id: undefined, title: `${cur.title} (part 2)`, parts: cur.parts.slice(mid) };
                  const next = [...base];
                  next.splice(idx, 1, s1, s2);
                  const norm = ensureStepIds(next, result.settings);
                  if (recordedSteps.length > 0) setRecordedSteps(norm);
                  updateSteps(norm);
                }}
                onMergeNext={(stepId) => {
                  const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                  const idx = findStepIndexById(base, stepId);
                  if (idx < 0 || idx >= base.length - 1) return;
                  const next = [...base];
                  const merged = {
                    ...next[idx],
                    parts: [...next[idx].parts, ...next[idx + 1].parts],
                  };
                  next.splice(idx, 2, merged);
                  const norm = ensureStepIds(next, result.settings);
                  if (recordedSteps.length > 0) setRecordedSteps(norm);
                  updateSteps(norm);
                }}
                onExportStep={(stepId) => {
                  setActiveStepId(stepId);
                  setExportInitialStepId(stepId);
                  setShowExportModal(true);
                }}
              />
            ) : tab === 'holders' ? (
              <HolderGraphPanel
                graph={holderGraph}
                selectedUnitId={holderSelectedUnitId}
                onSelectUnit={(uid, hIds) => {
                  setHolderSelectedUnitId(uid);
                  setHolderHighlightIds(hIds);
                  setActiveStepId(null);
                  setActiveSub(null);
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
                onSelectSubassembly={(sub) => {
                  setActiveSub(sub);
                  if (sub) setActiveStepId(null);
                }}
                onExplodeChange={setExplodeFactor}
              />
            )}
          </div>

          {result && result.checks.duplicates.length > 0 && (
            <div className="p-2.5 bg-[#FBF3D5] border-t border-[#0B2A4A]/30 text-[11px] text-[#0B2A4A] flex gap-2">
              <AlertTriangle size={14} className="shrink-0 mt-0.5 text-[#E4572E]" />
              <div>{result.checks.duplicates[0].message}</div>
            </div>
          )}
        </aside>

        {result && recordMode && (
          <ComponentsFinderPanel
            fileHash={result.file_hash}
            glbFiles={result.glb_files}
            tree={result.tree}
            recordedSteps={recordedSteps}
            activeStepIdx={recStepIdx}
            selectedSeqUnitId={selectedSeqUnitId}
            selectedUnitIds={selectedFinderUnitIds}
            hoveredUnitId={hoveredFinderUnitId ?? (hoveredId ? leafToUnit.get(hoveredId)?.id ?? null : null)}
            onSelectUnitIds={(ids, primary) => {
              setSelectedFinderUnitIds(ids);
              if (primary) {
                setSelectedSeqUnitId(primary);
                const u = result.tree.children.find((c) => c.id === primary);
                if (u) {
                  const sp = makeStepPartForUnit(u);
                  setSelectedId(sp.leaf_ids[0] ?? null);
                }
              } else {
                setSelectedId(null);
              }
            }}
            onHoverUnitId={(uid) => {
              setHoveredFinderUnitId(uid);
              if (uid) {
                const u = result.tree.children.find((c) => c.id === uid);
                if (u) {
                  const sp = makeStepPartForUnit(u);
                  setHoveredId(sp.leaf_ids[0] ?? null);
                }
              } else {
                setHoveredId(null);
              }
            }}
            onAddUnits={handleAddUnitsFromFinder}
            onPreviewEntry={(entry: ComponentEntry, resultsList: ComponentEntry[], pin = true) => {
              setPreviewState((prev) => {
                if (!pin && prev?.pinned) return prev;
                return { entry, results: resultsList, pinned: pin };
              });
            }}
            onSelectIn3D={(entry: ComponentEntry) => {
              setSelectedFinderUnitIds(new Set([entry.unitId]));
              setSelectedSeqUnitId(entry.unitId);
              setSelectedId(entry.leafIds[0] ?? null);
              setFocusSignal((s) => s + 1);
            }}
            onSearchMatchesChange={setSearchMatchLeafIds}
          />
        )}

        {result && recordMode && previewState && (() => {
          const findNodeById = (n: AssemblyNode, id: string): AssemblyNode | null => {
            if (n.id === id) return n;
            for (const c of n.children) {
              const hit = findNodeById(c, id);
              if (hit) return hit;
            }
            return null;
          };
          const previewNode = findNodeById(result.tree, previewState.entry.id);
          if (!previewNode) return null;
          const idxInRes = previewState.results.findIndex((r) => r.id === previewState.entry.id);
          const stepPart = defaultPartByUnitId.get(previewState.entry.unitId) ?? null;
          let liveSeqPos: number | null = null;
          let liveStepNum: number | null = null;
          let gPos = 0;
          for (const st of recordedSteps) {
            for (const sp of st.parts) {
              gPos += 1;
              if (sp.unit_id === previewState.entry.unitId && liveSeqPos === null) {
                liveSeqPos = gPos;
                liveStepNum = st.step_number;
              }
            }
          }
          const liveEntry: ComponentEntry = {
            ...previewState.entry,
            seqPos: liveSeqPos,
            stepNumber: liveStepNum,
          };
          return (
            <PartPreviewPanel
              fileHash={result.file_hash}
              entry={liveEntry}
              node={previewNode}
              tree={result.tree}
              glbFiles={result.glb_files}
              stepPart={stepPart}
              resultIndex={idxInRes}
              resultTotal={previewState.results.length}
              onPrev={() => {
                if (idxInRes > 0) {
                  setPreviewState({
                    ...previewState,
                    entry: previewState.results[idxInRes - 1],
                    pinned: true,
                  });
                }
              }}
              onNext={() => {
                if (idxInRes >= 0 && idxInRes < previewState.results.length - 1) {
                  setPreviewState({
                    ...previewState,
                    entry: previewState.results[idxInRes + 1],
                    pinned: true,
                  });
                }
              }}
              onAddToSequence={(ent) => handleAddUnitsFromFinder([ent.unitId], 'current_step', false)}
              onFocusInMainView={(ent) => {
                setSelectedFinderUnitIds(new Set([ent.unitId]));
                setSelectedSeqUnitId(ent.unitId);
                setSelectedId(ent.leafIds[0] ?? null);
                setFocusSignal((s) => s + 1);
              }}
              onClose={() => setPreviewState(null)}
            />
          );
        })()}

        <div className="flex-1 flex flex-col min-w-0">
          <main className="flex-1 relative min-h-0">
            {result ? (
              <>
                <CadViewer
                  tree={result.tree}
                  glbFiles={result.glb_files}
                  activeSubassembly={activeSub}
                  activeStep={activeStep}
                  previousLeafIds={previousLeafIds}
                  baseLeafIds={baseLeafIds}
                  prevMode={prevMode}
                  explodeFactor={explodeFactor}
                  hoveredId={hoveredId}
                  selectedId={selectedId}
                  onHover={setHoveredId}
                  onSelect={setSelectedId}
                  recordState={recordViewState}
                  playbackState={buildPlaybackState}
                  cameraBridgeRef={cameraBridgeRef}
                  holderHighlight={
                    tab === 'holders' && holderSelectedUnitId
                      ? {
                          selectedLeafIds: new Set(
                            makeStepPartForUnit(
                              result.tree.children.find((c) => c.id === holderSelectedUnitId) ??
                                result.tree.children[0]
                            ).leaf_ids
                          ),
                          holderLeafIds: new Set(
                            holderHighlightIds.flatMap((hid) => {
                              const hu = result.tree.children.find((c) => c.id === hid);
                              return hu ? makeStepPartForUnit(hu).leaf_ids : [];
                            })
                          ),
                        }
                      : null
                  }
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
                {!recordMode && !buildPlaybackMode && activeStep && activeStepIdx >= 0 && (
                  <StepSettingsPanel
                    step={activeStep}
                    stepIndex={activeStepIdx}
                    totalSteps={activeSteps.length}
                    allSteps={activeSteps}
                    allUnits={result.tree.children}
                    modelDiagonal={modelDiagonal}
                    projectSettings={result.settings}
                    whyOrder={whyOrder}
                    makeStepPart={makeStepPartForUnit}
                    canUndo={stepEditUndo.length > 0}
                    canRedo={stepEditRedo.length > 0}
                    onUndo={() => {
                      if (stepEditUndo.length === 0) return;
                      const prev = stepEditUndo[stepEditUndo.length - 1];
                      const cur = recordedSteps.length > 0 ? recordedSteps : result.steps;
                      setStepEditUndo((u) => u.slice(0, -1));
                      setStepEditRedo((r) => [...r, cur]);
                      if (recordedSteps.length > 0) setRecordedSteps(prev);
                      updateSteps(prev);
                    }}
                    onRedo={() => {
                      if (stepEditRedo.length === 0) return;
                      const nxt = stepEditRedo[stepEditRedo.length - 1];
                      const cur = recordedSteps.length > 0 ? recordedSteps : result.steps;
                      setStepEditRedo((r) => r.slice(0, -1));
                      setStepEditUndo((u) => [...u, cur]);
                      if (recordedSteps.length > 0) setRecordedSteps(nxt);
                      updateSteps(nxt);
                    }}
                    onUpdateStep={(updated) => {
                      if (!updated.step_id) return;
                      const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                      setStepEditUndo((u) => [...u.slice(-29), base]);
                      setStepEditRedo([]);
                      const next = updateStepById(base, updated.step_id, () => updated);
                      if (recordedSteps.length > 0) setRecordedSteps(next);
                      updateSteps(next);
                    }}
                    onApplyConfigToSteps={(targetIds, categories) => {
                      if (!activeStep?.config) return;
                      const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                      const targetSet = new Set(targetIds);
                      setStepEditUndo((u) => [...u.slice(-29), base]);
                      setStepEditRedo([]);
                      const next = base.map((s) =>
                        s.step_id && targetSet.has(s.step_id)
                          ? {
                              ...s,
                              config: copyStepConfigFields(
                                activeStep.config!,
                                s.config ?? activeStep.config!,
                                categories
                              ),
                            }
                          : s
                      );
                      if (recordedSteps.length > 0) setRecordedSteps(next);
                      updateSteps(next);
                    }}
                    onSaveCurrentCamera={() => {
                      const cam = cameraBridgeRef.current?.getCamera();
                      if (!cam || !activeStep?.step_id) return;
                      const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                      setStepEditUndo((u) => [...u.slice(-29), base]);
                      setStepEditRedo([]);
                      const next = updateStepById(base, activeStep.step_id, (s) => ({
                        ...s,
                        config: {
                          ...(s.config ?? activeStep.config!),
                          quadrant: 'custom',
                          camera_state: cam,
                        },
                      }));
                      if (recordedSteps.length > 0) setRecordedSteps(next);
                      updateSteps(next);
                    }}
                    onPickCustomDir={(unitId) => {
                      const cam = cameraBridgeRef.current?.getCamera();
                      if (!cam || !activeStep?.step_id) return;
                      const vx = cam.position[0] - cam.target[0];
                      const vy = cam.position[1] - cam.target[1];
                      const vz = cam.position[2] - cam.target[2];
                      const len = Math.hypot(vx, vy, vz) || 1;
                      const vec: [number, number, number] = [vx / len, vy / len, vz / len];
                      const base = recordedSteps.length > 0 ? recordedSteps : result.steps;
                      const next = updateStepById(base, activeStep.step_id, (s) => ({
                        ...s,
                        parts: s.parts.map((p) =>
                          p.unit_id === unitId ? { ...p, custom_dir: vec, remove_dir: vec } : p
                        ),
                      }));
                      if (recordedSteps.length > 0) setRecordedSteps(next);
                      updateSteps(next);
                    }}
                    onExportThisStep={(stepId) => {
                      setExportInitialStepId(stepId);
                      setShowExportModal(true);
                    }}
                  />
                )}
                {activeSub && (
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
              <div className="w-full h-full flex items-center justify-center text-sm text-slate-400">
                3D Viewer ready — load a STEP file
              </div>
            )}
          </main>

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
                steps={playbackSteps}
                activeStepId={activeStepId}
                isPlaying={isPlaying}
                explodeFactor={explodeFactor}
                prevMode={prevMode}
                onSelectStep={(stepId) => {
                  setActiveSub(null);
                  setActiveStepId(stepId);
                }}
                onTogglePlay={() => {
                  setActiveSub(null);
                  if (!activeStepId && playbackSteps.length > 0) {
                    setActiveStepId(playbackSteps[0]?.step_id ?? null);
                  }
                  setIsPlaying((p) => !p);
                }}
                onExplodeChange={setExplodeFactor}
                onPrevModeChange={setPrevMode}
              />
            )
          )}
        </div>
      </div>
      )}

      {recoveryItems.length > 0 && (
        <div className="px-4 py-1.5 bg-amber-100 border-b border-amber-300 text-xs text-amber-900 flex items-center justify-between">
          <span>
            Autosave recovery available for <strong>{recoveryItems[0].name}</strong> (
            {recoveryItems[0].source_filename})
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => openAsmprojPath(recoveryItems[0].recovery_path)}
              className="px-2.5 py-0.5 rounded bg-amber-700 text-white font-semibold"
            >
              Recover unsaved work
            </button>
            <button
              type="button"
              onClick={async () => {
                await fetch(`/api/asmproj/recovery/${encodeURIComponent(recoveryItems[0].project_id)}`, {
                  method: 'DELETE',
                });
                refreshRecentAndRecovery();
              }}
              className="px-2 py-0.5 rounded border border-amber-400 text-amber-900"
            >
              Discard
            </button>
          </div>
        </div>
      )}

      {projectNotice && (
        <div className="px-4 py-1.5 bg-blue-50 border-b border-blue-200 text-xs text-blue-900 flex items-center justify-between">
          <span>{projectNotice}</span>
          <button type="button" onClick={() => setProjectNotice(null)} className="font-bold">
            ×
          </button>
        </div>
      )}

      {showExportModal && result && (
        <ExportPdfModal
          result={result}
          activeStep={findStepById(activeSteps, exportInitialStepId ?? activeStepId)}
          projectId={asmprojId}
          initialMode={exportInitialStepId ? 'static' : 'static'}
          initialScope={exportInitialStepId || activeStepId ? 'step' : 'all'}
          dirty={dirty}
          onBeforeExport={saveProject}
          onClose={() => {
            setExportInitialStepId(null);
            setShowExportModal(false);
          }}
        />
      )}

      {showSettings && result && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div
            data-testid="project-settings-modal"
            className="bg-white rounded-lg border border-slate-200 shadow-xl w-[460px] max-h-[85vh] overflow-y-auto p-4 text-xs space-y-3"
          >
            <div className="font-bold text-sm text-[#0B2A4A]">Project &amp; Sequencer Settings</div>
            <label className="flex items-center justify-between">
              <span>Lock Camera Across Steps</span>
              <input
                type="checkbox"
                checked={result.settings.lock_camera}
                onChange={(e) => updateSettings({ lock_camera: e.target.checked })}
              />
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
              <span>Up Axis</span>
              <select
                value={result.settings.up_axis ?? 'auto'}
                onChange={(e) =>
                  updateSettings({
                    up_axis: e.target.value as 'auto' | '+Y' | '+Z' | '-Y' | '-Z',
                  })
                }
                className="border border-slate-300 rounded px-2 py-1"
              >
                <option value="auto">Auto-detect</option>
                <option value="+Y">+Y</option>
                <option value="+Z">+Z</option>
                <option value="-Y">-Y</option>
                <option value="-Z">-Z</option>
              </select>
            </label>
            <label className="flex items-center justify-between">
              <span>Units</span>
              <input
                type="text"
                value={result.settings.units}
                onChange={(e) => updateSettings({ units: e.target.value })}
                className="border border-slate-300 rounded px-2 py-1 w-24"
              />
            </label>

            <div className="border-t border-slate-200 pt-2">
              <div className="font-bold text-[11px] uppercase text-slate-500 mb-2">
                Dynamic Sequencer Thresholds
              </div>
              <div className="grid grid-cols-2 gap-2">
                {(
                  [
                    ['min_holders', 'Min holders', 1, 0, 5],
                    ['overlap_tolerance_mm', 'Overlap tol (mm)', 0.5, 0, 20],
                    ['contact_tolerance_mm', 'Contact tol (mm)', 0.5, 0, 20],
                    ['base_band_ratio', 'Base band ratio', 0.01, 0.01, 0.5],
                    ['side_overlap_ratio', 'Side overlap ratio', 0.05, 0.05, 1],
                    ['thin_aspect_ratio', 'Thin aspect ratio', 0.01, 0.01, 0.5],
                    ['elongated_aspect_ratio', 'Elongated ratio', 0.1, 1.1, 10],
                    ['hardware_vol_ratio', 'Hardware vol ratio', 0.01, 0.001, 0.5],
                    ['perimeter_margin_ratio', 'Perimeter ratio', 0.02, 0.01, 0.5],
                    ['min_steps', 'Min steps', 1, 1, 30],
                    ['max_steps', 'Max steps', 1, 2, 50],
                    ['candidate_directions', 'Candidate dirs', 1, 6, 14],
                  ] as const
                ).map(([key, label, stepVal, minVal, maxVal]) => {
                  const curSeq = result.settings.sequencer ?? {
                    min_holders: 1,
                    overlap_tolerance_mm: 1.5,
                    contact_tolerance_mm: 2.0,
                    base_band_ratio: 0.08,
                    side_overlap_ratio: 0.25,
                    thin_aspect_ratio: 0.08,
                    elongated_aspect_ratio: 1.6,
                    hardware_vol_ratio: 0.05,
                    perimeter_margin_ratio: 0.12,
                    min_steps: 8,
                    max_steps: 15,
                    candidate_directions: 14,
                  };
                  return (
                    <label key={key} className="flex items-center justify-between gap-1 bg-slate-50 px-2 py-1 rounded border border-slate-200">
                      <span className="text-[11px]">{label}</span>
                      <input
                        type="number"
                        step={stepVal}
                        min={minVal}
                        max={maxVal}
                        value={curSeq[key]}
                        onChange={(e) =>
                          updateSettings({
                            sequencer: {
                              ...curSeq,
                              [key]: parseFloat(e.target.value) || minVal,
                            },
                          })
                        }
                        className="w-16 px-1 py-0.5 text-right border border-slate-300 rounded bg-white text-[11px]"
                      />
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setShowSettings(false)}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {result && showStepBoard && (
        <StepBoardPanel
          fileHash={result.file_hash}
          allUnits={result.tree.children}
          steps={recordedSteps.length > 0 ? recordedSteps : result.steps}
          autoSteps={result.steps}
          maxPartsPerStep={result.settings.max_parts_per_step}
          selectedUnitIds={selectedFinderUnitIds}
          historyPast={boardHistoryPast}
          historyFuture={boardHistoryFuture}
          makeStepPart={makeStepPartForUnit}
          onCommitSteps={(nextSteps, label) => {
            const prevSteps = recordedSteps.length > 0 ? recordedSteps : result.steps;
            setBoardHistoryPast((past) => [
              ...past.slice(-49),
              {
                id: `${Date.now()}_${Math.random()}`,
                label,
                timestamp: new Date().toISOString(),
                steps: prevSteps,
              },
            ]);
            setBoardHistoryFuture([]);
            const norm = ensureStepIds(nextSteps, result?.settings);
            setRecordedSteps(norm);
            setResult((r) => (r ? { ...r, steps: norm } : r));
            setDirty(true);
            setSaveMsg(null);
          }}
          onUndo={() => {
            if (boardHistoryPast.length === 0) return;
            const prev = boardHistoryPast[boardHistoryPast.length - 1];
            const cur = recordedSteps.length > 0 ? recordedSteps : result.steps;
            setBoardHistoryFuture((f) => [
              { id: `${Date.now()}`, label: prev.label, timestamp: new Date().toISOString(), steps: cur },
              ...f,
            ]);
            setBoardHistoryPast((p) => p.slice(0, -1));
            setRecordedSteps(prev.steps);
            setResult((r) => (r ? { ...r, steps: prev.steps } : r));
            setDirty(true);
          }}
          onRedo={() => {
            if (boardHistoryFuture.length === 0) return;
            const nxt = boardHistoryFuture[0];
            const cur = recordedSteps.length > 0 ? recordedSteps : result.steps;
            setBoardHistoryPast((p) => [
              ...p,
              { id: `${Date.now()}`, label: nxt.label, timestamp: new Date().toISOString(), steps: cur },
            ]);
            setBoardHistoryFuture((f) => f.slice(1));
            setRecordedSteps(nxt.steps);
            setResult((r) => (r ? { ...r, steps: nxt.steps } : r));
            setDirty(true);
          }}
          onSelectUnitIds={(ids, primary) => {
            setSelectedFinderUnitIds(ids);
            if (primary) {
              setSelectedSeqUnitId(primary);
              const u = result.tree.children.find((c) => c.id === primary);
              if (u) setSelectedId(makeStepPartForUnit(u).leaf_ids[0] ?? null);
            }
          }}
          onClose={() => setShowStepBoard(false)}
        />
      )}

      {saveModalMode && result && (
        <SaveProjectModal
          mode={saveModalMode}
          defaultName={asmprojPath ? asmprojName : result.assembly_name}
          defaultDir={defaultProjectsDir}
          defaultEmbed={result.settings.embed_step_default ?? true}
          onConfirm={async ({ name, targetPath, embedStep, description }) => {
            await saveAsmprojFile({
              mode: saveModalMode,
              name,
              targetPath,
              embedStep,
              description,
            });
            setSaveModalMode(null);
          }}
          onClose={() => setSaveModalMode(null)}
        />
      )}

      {showNewFromStep && (
        <NewFromStepModal
          defaultDir={defaultProjectsDir}
          onCreated={(data) => {
            if (data.result) {
              setResult(data.result);
              setRecordedSteps(data.result.recorded_sequence?.steps ?? []);
              setAsmprojPath(data.file_path);
              setAsmprojId(data.manifest.project_id);
              setAsmprojName(data.manifest.name);
              setAsmprojCreatedAt(data.manifest.created_at);
              setAsmprojSaveCount(data.manifest.save_count);
              setAsmprojEmbedStep(data.manifest.source_model.embed_mode === 'embedded');
              setDirty(false);
              setShowDashboard(false);
              setShowNewFromStep(false);
              refreshRecentAndRecovery();
            }
          }}
          onClose={() => setShowNewFromStep(false)}
        />
      )}

      {showOpenModal && (
        <OpenProjectModal
          recentProjects={recentProjects}
          onOpenPath={(p, ro) => openAsmprojPath(p, { readOnly: ro })}
          onImportBundle={async (file) => {
            const fd = new FormData();
            fd.append('file', file);
            const r = await fetch('/api/asmproj/import-bundle', { method: 'POST', body: fd });
            if (r.ok) {
              const data = await r.json();
              if (data.result) {
                setResult(data.result);
                setRecordedSteps(data.result.recorded_sequence?.steps ?? []);
                setAsmprojPath(data.file_path);
                setAsmprojId(data.manifest.project_id);
                setAsmprojName(data.manifest.name);
                setDirty(false);
                setShowOpenModal(false);
                setShowDashboard(false);
                refreshRecentAndRecovery();
              }
            }
          }}
          onRemoveFromList={async (pid) => {
            await fetch(`/api/projects/${encodeURIComponent(pid)}/remove-from-list`, {
              method: 'POST',
            });
            refreshRecentAndRecovery();
          }}
          onClose={() => setShowOpenModal(false)}
        />
      )}

      {pendingAction && (
        <UnsavedPromptModal
          projectName={asmprojPath ? asmprojName : result?.assembly_name ?? 'Untitled'}
          onSave={async () => {
            if (asmprojPath && !asmprojReadOnly) await saveProject();
            else setSaveModalMode('save_as');
            const act = pendingAction;
            setPendingAction(null);
            act();
          }}
          onDontSave={() => {
            const act = pendingAction;
            setPendingAction(null);
            act();
          }}
          onCancel={() => setPendingAction(null)}
        />
      )}

      {relinkPrompt && (
        <RelinkStepModal
          expectedFilename={relinkPrompt.expectedFilename}
          hashMismatch={relinkPrompt.hashMismatch}
          onRelink={(path, treatAsUpdated) =>
            openAsmprojPath(relinkPrompt.filePath, {
              relinkStepPath: path,
              treatAsUpdated,
            })
          }
          onClose={() => setRelinkPrompt(null)}
        />
      )}
    </div>
  );
}

export default App;
