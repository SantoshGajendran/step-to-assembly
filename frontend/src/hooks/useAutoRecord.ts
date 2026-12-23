import { useEffect, useRef, useState } from 'react';
import type {
  AssemblyStep,
  AutoRecordGranularity,
  CategoryProfileChoice,
  ImportResult,
  JobStatus,
  JointSpec,
  PrecedenceDAG,
  SequenceDiagnosticIssue,
  SequenceStrategyChoice,
  StrategyScore,
} from '../types';

export interface AutoRecordDeps {
  result: ImportResult | null;
  activeSteps: AssemblyStep[];
  recordedSteps: AssemblyStep[];
  uploadTokenRef: React.MutableRefObject<number>;
  onResultUpdated: (updater: (prev: ImportResult | null) => ImportResult | null) => void;
  onActiveVariantUpdated: (vid: string) => void;
  onPushRecordedSteps: (steps: AssemblyStep[], preserveMountingTree?: boolean) => void;
  onSequenceSourceRecorded: () => void;
  onClearHighlights: () => void;
}

export function useAutoRecord(deps: AutoRecordDeps) {
  const [autoRecordJob, setAutoRecordJob] = useState<JobStatus | null>(null);
  const [autoRecordWarnings, setAutoRecordWarnings] = useState<string[]>([]);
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
  const [validationNote, setValidationNote] = useState<string | null>(null);

  const autoRecordTokenRef = useRef(0);
  const abortCtrlRef = useRef<AbortController | null>(null);

  useEffect(() => {
    abortCtrlRef.current?.abort();
    abortCtrlRef.current = new AbortController();
    autoRecordTokenRef.current += 1;
    return () => {
      abortCtrlRef.current?.abort();
    };
  }, [deps.result?.file_hash]);

  const resetAutoRecordDiagnostics = () => {
    setSequenceDiagnostics([]);
    setStrategyScores([]);
    setSelectedStrategy(null);
    setRungSummary([]);
    setRawWarningsCount(0);
    setAcceptedManualCount(0);
    setDetectedJoints([]);
    setForcedPrecedence([]);
    setDeadlockSccs([]);
    setPrecedenceDag(null);
    setValidationNote(null);
    setAutoRecordWarnings([]);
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
    const targetResult = overrideResult ?? deps.result;
    if (!targetResult) return;
    const baseSteps = overrideResult
      ? overrideResult.recorded_sequence?.steps ?? []
      : mode === 'selection'
      ? deps.activeSteps
      : deps.recordedSteps;
    if (mode === 'full' && baseSteps.some((step) => step.locked)) {
      setAutoRecordWarnings([
        'Full Auto-Record would overwrite locked steps. Unlock them or choose Auto-Record Remaining.',
      ]);
      return;
    }
    const effStrategy = overrideStrategy ?? targetResult.settings.sequence_strategy ?? 'auto';
    const effProfile = overrideProfile ?? targetResult.settings.category_profile ?? 'generic';
    const effFastenerOrder = overrideFastenerOrder ?? targetResult.settings.fastener_order ?? 'after_host';
    const uploadTok = deps.uploadTokenRef.current;
    const recTok = ++autoRecordTokenRef.current;
    abortCtrlRef.current?.abort();
    const ctrl = new AbortController();
    abortCtrlRef.current = ctrl;
    const targetHash = targetResult.file_hash;

    let res: Response;
    try {
      res = await fetch(`/api/project/${targetHash}/auto-record`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: ctrl.signal,
        body: JSON.stringify({
          mode,
          granularity,
          existing_steps: baseSteps,
          selected_step_numbers: selectedStepNumbers ?? [],
          strategy: effStrategy,
          category_profile: effProfile,
          fastener_order: effFastenerOrder,
          settings: targetResult.settings,
          variant_id: targetResult.active_variant_id ?? null,
        }),
      });
    } catch (error) {
      if (ctrl.signal.aborted) return;
      if (deps.uploadTokenRef.current === uploadTok && autoRecordTokenRef.current === recTok) {
        setAutoRecordWarnings([
          error instanceof Error ? `Auto-Record request failed: ${error.message}` : 'Auto-Record request failed.',
        ]);
      }
      return;
    }
    if (deps.uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) return;
    if (!res.ok) {
      const error = await res.json().catch(() => ({}));
      setAutoRecordWarnings([
        typeof error?.detail === 'string' ? error.detail : `Auto-Record was rejected (HTTP ${res.status}).`,
      ]);
      return;
    }
    const jobInit: JobStatus = await res.json();
    if (deps.uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) return;
    setAutoRecordJob(jobInit);
    setStrategyScores([]);

    let pollFailures = 0;
    while (deps.uploadTokenRef.current === uploadTok && autoRecordTokenRef.current === recTok && !ctrl.signal.aborted) {
      let jd: JobStatus;
      try {
        const jr = await fetch(`/api/jobs/${jobInit.job_id}`, { signal: ctrl.signal });
        if (!jr.ok) {
          throw new Error(`Auto-Record polling failed (HTTP ${jr.status})`);
        }
        jd = await jr.json();
        pollFailures = 0;
      } catch (err) {
        if (ctrl.signal.aborted) break;
        pollFailures += 1;
        if (pollFailures >= 3) {
          setAutoRecordWarnings([err instanceof Error ? err.message : 'Auto-Record polling failed.']);
          setAutoRecordJob(null);
          break;
        }
        await new Promise((r) => setTimeout(r, 400 * pollFailures));
        continue;
      }
      if (deps.uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) break;
      setAutoRecordJob(jd);
      if (jd.status !== 'done' && jd.status !== 'error' && jd.status !== 'cancelled') {
        try {
          const liveMetaResp = await fetch(`/api/jobs/${jobInit.job_id}/auto-record-meta`, { signal: ctrl.signal });
          if (liveMetaResp.ok) {
            const liveMeta = await liveMetaResp.json();
            if (Array.isArray(liveMeta.strategy_scores) && liveMeta.strategy_scores.length > 0) {
              setStrategyScores(liveMeta.strategy_scores);
            }
          }
        } catch {
          // Non-fatal while polling
        }
      }
      if (jd.status === 'done' && jd.result?.recorded_sequence) {
        const metaResp = await fetch(`/api/jobs/${jobInit.job_id}/auto-record-meta`, { signal: ctrl.signal });
        if (deps.uploadTokenRef.current !== uploadTok || autoRecordTokenRef.current !== recTok) break;
        if (metaResp.ok) {
          const meta = await metaResp.json();
          const diags: SequenceDiagnosticIssue[] = Array.isArray(meta.diagnostics) ? meta.diagnostics : [];
          deps.onResultUpdated((current) =>
            current
              ? {
                  ...current,
                  mounting_tree: meta.mounting_tree ?? current.mounting_tree,
                  build_variants: jd.result?.build_variants ?? current.build_variants,
                  active_variant_id: jd.result?.active_variant_id ?? current.active_variant_id,
                  recorded_sequence: jd.result?.recorded_sequence ?? current.recorded_sequence,
                }
              : current
          );
          if (jd.result?.active_variant_id) {
            deps.onActiveVariantUpdated(jd.result.active_variant_id);
          }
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
          const simSkipped = Boolean(meta.simulation_skipped);
          setValidationNote(
            unres === 0
              ? simSkipped
                ? `Auto-Recorded (${meta.selected_strategy || effStrategy}): 0 heuristic issues (physics simulation skipped — run Verify to simulate).`
                : `Auto-Recorded (${meta.selected_strategy || effStrategy}): 0 unresolved issues.`
              : simSkipped
              ? `Auto-Recorded (${meta.selected_strategy || effStrategy}): ${unres} unresolved root issue(s) (physics simulation skipped — run Verify to simulate).`
              : `Auto-Recorded (${meta.selected_strategy || effStrategy}): ${unres} unresolved root issue(s).`
          );
        }
        deps.onPushRecordedSteps(jd.result.recorded_sequence.steps, true);
        deps.onSequenceSourceRecorded();
        deps.onClearHighlights();
        break;
      }
      if (jd.status === 'error') {
        setAutoRecordWarnings([jd.error || 'Auto-Record failed. Review sequence rules and try again.']);
        break;
      }
      if (jd.status === 'cancelled') {
        setValidationNote('Auto-Record cancelled.');
        break;
      }
      await new Promise((r) => setTimeout(r, 250));
    }
  };

  return {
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
    resetAutoRecordDiagnostics,
    handleAutoRecord,
  };
}
