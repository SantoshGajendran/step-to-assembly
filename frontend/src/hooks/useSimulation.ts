import { useEffect, useMemo, useRef, useState } from 'react';
import { cancelJob, fetchSimulationBadge } from '../api';
import type {
  AssemblyStep,
  ImportResult,
  JobStatus,
  SimulationBadge,
  SimulationReport,
} from '../types';

export function useSimulation(
  result: ImportResult | null,
  activeSteps: AssemblyStep[],
  sequenceSource: 'automatic' | 'recorded',
  activeVariantId: string | null,
  dirty: boolean,
  onBadgeUpdated?: (variantId: string, badge: SimulationBadge) => void
) {
  const [simJob, setSimJob] = useState<JobStatus | null>(null);
  const [simReport, setSimReport] = useState<SimulationReport | null>(null);
  const [simBadge, setSimBadge] = useState<SimulationBadge | null>(null);
  const [showSimPanel, setShowSimPanel] = useState(false);
  const simTokenRef = useRef(0);
  const pollAbortRef = useRef<AbortController | null>(null);
  const activeSimulationJobRef = useRef<string | null>(null);
  const lastCompletedSimJobIdRef = useRef<string | null>(null);
  const simulatedFileHashRef = useRef<string | null>(null);
  const lastPhysicsSigRef = useRef<string>('');

  const simSettingsKey = useMemo(() => {
    const s = result?.settings;
    if (!s) return '';
    return JSON.stringify({
      up_axis: s.up_axis,
      build_axis: s.build_axis ?? null,
      tolerance_mm: s.tolerance_mm,
      fit_tolerance_mm: s.fit_tolerance_mm,
      solver_rule_version: s.solver_rule_version ?? 3,
      suppressed_leaf_ids: s.suppressed_leaf_ids ?? [],
      anchor_unit_id: s.anchor_unit_id ?? null,
      anchor_instance_path: s.anchor_instance_path ?? null,
      anchor_part_no: s.anchor_part_no ?? null,
      role_overrides: s.role_overrides ?? {},
      joints: s.joints ?? [],
      sequence_strategy: s.sequence_strategy,
      category_profile: s.category_profile,
      fastener_order: s.fastener_order,
      line_axis: s.line_axis ?? null,
      exposure_band_margin: s.exposure_band_margin,
    });
  }, [result?.settings]);

  const simPhysicsKey = useMemo(() => {
    return JSON.stringify(
      activeSteps.map((st) => ({
        n: st.step_number,
        op: st.operation ?? 'place',
        lk: Boolean(st.locked),
        parts: st.parts.map((p) => ({
          id: p.unit_id,
          lids: p.leaf_ids,
          dir: p.remove_dir.map((v) => Math.round(v * 1e4)),
          dist: Math.round(p.explode_dist * 100),
          man: Boolean(p.manual_insertion),
          lf: Boolean(p.requires_loose_fit),
        })),
      })),
    );
  }, [activeSteps]);

  const combinedPhysicsSig = `${result?.file_hash ?? ''}|${sequenceSource}|${activeVariantId ?? ''}|${simSettingsKey}|${simPhysicsKey}`;

  useEffect(() => {
    if (lastPhysicsSigRef.current === combinedPhysicsSig) {
      return;
    }
    lastPhysicsSigRef.current = combinedPhysicsSig;
    simTokenRef.current += 1;
    if (activeSimulationJobRef.current) {
      void cancelJob(activeSimulationJobRef.current);
      activeSimulationJobRef.current = null;
    }
    const wasSimForFile = Boolean(result?.file_hash && simulatedFileHashRef.current === result.file_hash);
    if (result?.file_hash && simulatedFileHashRef.current && simulatedFileHashRef.current !== result.file_hash) {
      simulatedFileHashRef.current = null;
    }
    setSimReport(null);
    setSimJob(null);
    lastCompletedSimJobIdRef.current = null;
    setSimBadge({
      status: wasSimForFile ? 'stale' : 'not_simulated',
      label: wasSimForFile ? 'Stale (needs re-simulation)' : 'Not simulated for the current project state',
      variant_id: activeVariantId,
      step_state_hash: '',
      saved_state_hash: '',
      simulator_version: '',
      assumptions: [],
    });

    if (!result?.file_hash || dirty) return;
    const ctrl = new AbortController();
    fetchSimulationBadge(result.file_hash, activeVariantId, ctrl.signal, sequenceSource)
      .then((badge) => {
        if (ctrl.signal.aborted) return;
        setSimBadge(badge);
        if (activeVariantId) {
          onBadgeUpdated?.(activeVariantId, badge);
        }
      })
      .catch(() => {
        // Ignore abort / unavailable badge lookup
      });
    return () => ctrl.abort();
  }, [combinedPhysicsSig, result?.file_hash, activeVariantId, dirty]);

  const handleCancelSimulation = async () => {
    simTokenRef.current += 1;
    if (simJob?.job_id) {
      await cancelJob(simJob.job_id);
    }
    activeSimulationJobRef.current = null;
    setSimJob(null);
  };

  const handleRunSimulation = async () => {
    if (!result || activeSteps.length === 0) return;
    pollAbortRef.current?.abort();
    const pollCtrl = new AbortController();
    pollAbortRef.current = pollCtrl;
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
          variant_id: activeVariantId,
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

      let pollFailures = 0;
      while (
        job.status === 'queued' ||
        job.status === 'checking' ||
        job.status === 'parsing' ||
        job.status === 'tessellating'
      ) {
        await new Promise((r) => setTimeout(r, 450));
        if (simTokenRef.current !== token) return;
        try {
          const pollRes = await fetch(`/api/jobs/${job.job_id}`, { signal: pollCtrl.signal });
          if (!pollRes.ok) {
            throw new Error(`Simulation status check failed (HTTP ${pollRes.status})`);
          }
          job = await pollRes.json();
          pollFailures = 0;
          setSimJob(job);
        } catch (pollErr) {
          if (pollCtrl.signal.aborted || simTokenRef.current !== token) return;
          pollFailures += 1;
          if (pollFailures >= 3) {
            throw pollErr instanceof Error ? pollErr : new Error('Simulation polling failed');
          }
          await new Promise((r) => setTimeout(r, 350 * pollFailures));
        }
      }
      if (simTokenRef.current !== token) return;
      if (job.status === 'error') {
        activeSimulationJobRef.current = null;
        setSimJob(job);
        return;
      }
      if (job.status === 'cancelled') {
        lastCompletedSimJobIdRef.current = job.job_id;
        activeSimulationJobRef.current = null;
        setSimJob(null);
        return;
      }
      if (job.status === 'done') {
        simulatedFileHashRef.current = result.file_hash;
        const repRes = await fetch(`/api/jobs/${job.job_id}/simulate-report`, {
          signal: pollCtrl.signal,
        });
        let loadedRep: SimulationReport | null = null;
        if (repRes.ok) {
          loadedRep = await repRes.json();
          setSimReport(loadedRep);
        } else {
          setSimJob({
            ...job,
            status: 'error',
            stage: 'Report unavailable',
            error: `Could not load simulation report (HTTP ${repRes.status}).`,
          });
          return;
        }
        const badgeParams = new URLSearchParams();
        if (activeVariantId) badgeParams.set('variant_id', activeVariantId);
        if (sequenceSource) badgeParams.set('sequence_source', sequenceSource);
        const badgeQuery = badgeParams.toString() ? `?${badgeParams.toString()}` : '';
        const badgeRes = await fetch(`/api/project/${result.file_hash}/simulation-badge${badgeQuery}`, {
          signal: pollCtrl.signal,
        });
        if (badgeRes.ok) {
          const bData: SimulationBadge = await badgeRes.json();
          // B2.2: Never fabricate a green "passed" badge for unsaved (dirty) or stale states.
          let resolvedBadge = bData;
          if (bData.status === 'not_simulated' && loadedRep && !dirty) {
            const unchk = loadedRep.unchecked_items?.length ?? 0;
            const isAmber = loadedRep.verdict === 'amber';
            const isOk = loadedRep.verdict === 'green' || isAmber;
            resolvedBadge = {
              status: isOk ? (unchk > 0 || isAmber ? 'passed_with_unchecked' : 'passed') : 'failed',
              label: isOk
                ? unchk > 0
                  ? `Passed with ${unchk} unchecked`
                  : isAmber
                  ? 'Passed with warnings (amber)'
                  : 'Passed (modelled checks)'
                : `Failed (${loadedRep.red_count} blocking)`,
              variant_id: activeVariantId,
              step_state_hash: loadedRep.step_state_hash,
              saved_state_hash: '',
              simulator_version: loadedRep.simulator_version,
              verdict: loadedRep.verdict,
              assumptions: loadedRep.assumptions ?? [],
              unchecked_items: loadedRep.unchecked_items ?? [],
            };
          } else if (dirty && bData.status !== 'stale') {
            resolvedBadge = {
              ...bData,
              status: 'stale',
              label: 'Unsaved edits — save & re-simulate to verify',
            };
          }
          setSimBadge(resolvedBadge);
          if (activeVariantId && !dirty) {
            onBadgeUpdated?.(activeVariantId, resolvedBadge);
          }
        }
        lastCompletedSimJobIdRef.current = job.job_id;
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

  return {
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
  };
}
