import React, { useEffect, useMemo, useState } from 'react';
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
import { ActiveStepInspector, StepListEditor } from './components/StepEditorPanel';
import { ExportPdfModal } from './components/ExportPdfModal';
import { BaseSuggestion, RecordSequencePanel, SelectionLevel } from './components/RecordSequencePanel';
import { BuildPlaybackBar, PlaybackOverlays } from './components/BuildPlaybackBar';
import type { AssemblyNode, AssemblyStep, ImportResult, JobStatus, ProjectSettings, StepPart, SubassemblySpec } from './types';

export function App() {
  const [job, setJob] = useState<JobStatus | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [tab, setTab] = useState<'steps' | 'subs' | 'tree'>('steps');
  const [activeSub, setActiveSub] = useState<SubassemblySpec | null>(null);
  const [activeStepIdx, setActiveStepIdx] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [prevMode, setPrevMode] = useState<'grey' | 'transparent'>('grey');
  const [explodeFactor, setExplodeFactor] = useState(0.85);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);

  // C1: Click-to-sequence recording state
  const [recordMode, setRecordMode] = useState(false);
  const [recordedSteps, setRecordedSteps] = useState<AssemblyStep[]>([]);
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
        setResult(data.result);
        setActiveSub(null);
        setDirty(false);
        setRecordedSteps(data.result.recorded_sequence?.steps ?? []);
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
        if (stepParam) {
          const idx = Math.max(0, Math.min(data.result.steps.length - 1, parseInt(stepParam, 10) - 1));
          if (!Number.isNaN(idx)) setActiveStepIdx(idx);
        } else {
          setActiveStepIdx(null);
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
    const renumbered = nextSteps.map((s, idx) => ({ ...s, step_number: idx + 1 }));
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

  const saveProject = async () => {
    if (!result) return;
    const baseUnit = recordedSteps[0]?.parts[0];
    const recPayload =
      recordedSteps.length > 0 || result.recorded_sequence
        ? {
            steps: recordedSteps.map((s, i) => ({ ...s, step_number: i + 1 })),
            base_unit_id: baseUnit?.unit_id ?? null,
            base_instance_path: baseUnit?.instance_path ?? null,
            updated_at: new Date().toISOString(),
          }
        : null;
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
      setDirty(false);
      setSaveMsg('Saved');
    }
  };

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
    const params = new URLSearchParams(window.location.search);
    if (params.get('autoload') === '1') {
      loadSample();
    }
  }, []);

  useEffect(() => {
    if (!isPlaying || !result || result.steps.length === 0) return;
    const timer = setInterval(() => {
      setActiveStepIdx((prev) => {
        if (prev === null) return 0;
        if (prev + 1 >= result.steps.length) {
          setIsPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 1800);
    return () => clearInterval(timer);
  }, [isPlaying, result]);

  const activeStep = useMemo(() => {
    if (!result || activeStepIdx === null) return null;
    return result.steps[activeStepIdx] ?? null;
  }, [result, activeStepIdx]);

  const previousLeafIds = useMemo(() => {
    const ids = new Set<string>();
    if (!result || activeStepIdx === null) return ids;
    for (let i = 0; i < activeStepIdx; i++) {
      for (const sp of result.steps[i].parts) {
        for (const lid of sp.leaf_ids) ids.add(lid);
      }
    }
    return ids;
  }, [result, activeStepIdx]);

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
    return {
      enabled: recordMode,
      sequencedLeafIds: seqLeaf,
      justAddedLeafIds: justLeaf,
      hiddenLeafIds,
      isolatedLeafIds,
      showGhosts,
      xrayMode,
      onRecordClick: (leafId: string) => {
        if (!result) return;
        const unit = leafToUnit.get(leafId);
        if (!unit) return;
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
  ]);

  return (
    <div className="h-screen w-screen flex flex-col overflow-hidden bg-slate-50">
      <header className="h-12 bg-[#0B2A4A] text-white px-4 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-3">
          <span className="font-bold text-sm tracking-wide">STEP-to-Assembly</span>
          {result && (
            <span className="text-xs px-2 py-0.5 rounded bg-white/15 text-slate-100">
              {result.assembly_name} • {result.total_instances} parts • {result.steps.length} steps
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
                onClick={() => {
                  setRecordMode((r) => !r);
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
              Steps ({result?.steps.length ?? 0})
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
                activeStepIdx={buildPlaybackMode ? (playbackCounterInfo?.stepIdx ?? 0) : activeStepIdx}
                onSelectStep={(idx) => {
                  if (buildPlaybackMode) {
                    setBuildPlaying(false);
                    setBuildCursor(buildModeType === 'step' ? idx : stepBoundaries[idx] ?? 0);
                  } else {
                    setActiveSub(null);
                    setActiveStepIdx(idx);
                  }
                }}
                onMovePart={(fromIdx, unitId, toIdx) => {
                  const next = result.steps.map((s) => ({ ...s, parts: [...s.parts] }));
                  const pIdx = next[fromIdx].parts.findIndex((p) => p.unit_id === unitId);
                  if (pIdx < 0) return;
                  const [moved] = next[fromIdx].parts.splice(pIdx, 1);
                  next[toIdx].parts.push(moved);
                  updateSteps(next.filter((s) => s.parts.length > 0));
                }}
                onReorderStep={(idx, delta) => {
                  const target = idx + delta;
                  if (target < 0 || target >= result.steps.length) return;
                  const next = [...result.steps];
                  [next[idx], next[target]] = [next[target], next[idx]];
                  updateSteps(next);
                  setActiveStepIdx(target);
                }}
                onSplitStep={(idx) => {
                  const cur = result.steps[idx];
                  if (cur.parts.length < 2) return;
                  const mid = Math.ceil(cur.parts.length / 2);
                  const s1 = { ...cur, parts: cur.parts.slice(0, mid) };
                  const s2 = { ...cur, title: `${cur.title} (part 2)`, parts: cur.parts.slice(mid) };
                  const next = [...result.steps];
                  next.splice(idx, 1, s1, s2);
                  updateSteps(next);
                }}
                onMergeNext={(idx) => {
                  if (idx >= result.steps.length - 1) return;
                  const next = [...result.steps];
                  const merged = {
                    ...next[idx],
                    parts: [...next[idx].parts, ...next[idx + 1].parts],
                  };
                  next.splice(idx, 2, merged);
                  updateSteps(next);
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
                  if (sub) setActiveStepIdx(null);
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
                  prevMode={prevMode}
                  explodeFactor={explodeFactor}
                  hoveredId={hoveredId}
                  selectedId={selectedId}
                  onHover={setHoveredId}
                  onSelect={setSelectedId}
                  recordState={recordViewState}
                  playbackState={buildPlaybackState}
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
                {!buildPlaybackMode && activeStep && activeStepIdx !== null && (
                  <ActiveStepInspector
                    step={activeStep}
                    onUpdateStep={(updated) => {
                      const next = [...result.steps];
                      next[activeStepIdx] = updated;
                      updateSteps(next);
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
                steps={result.steps}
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
              />
            )
          )}
        </div>
      </div>

      {showExportModal && result && (
        <ExportPdfModal
          result={result}
          activeStep={activeStep}
          dirty={dirty}
          onBeforeExport={saveProject}
          onClose={() => setShowExportModal(false)}
        />
      )}

      {showSettings && result && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-lg border border-slate-200 shadow-xl w-96 p-4 text-xs space-y-3">
            <div className="font-bold text-sm text-[#0B2A4A]">Project Settings</div>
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
              <span>Units</span>
              <input
                type="text"
                value={result.settings.units}
                onChange={(e) => updateSettings({ units: e.target.value })}
                className="border border-slate-300 rounded px-2 py-1 w-24"
              />
            </label>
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
    </div>
  );
}

export default App;
