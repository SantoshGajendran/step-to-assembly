import { useEffect, useRef, useState } from 'react';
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
  const activeSimulationJobRef = useRef<string | null>(null);
  const simulatedFileHashRef = useRef<string | null>(null);

  useEffect(() => {
    simTokenRef.current += 1;
    if (activeSimulationJobRef.current) {
      fetch(`/api/jobs/${activeSimulationJobRef.current}/cancel`, { method: 'POST' }).catch(() => {});
      activeSimulationJobRef.current = null;
    }
    const wasSimForFile = Boolean(result?.file_hash && simulatedFileHashRef.current === result.file_hash);
    if (result?.file_hash && simulatedFileHashRef.current && simulatedFileHashRef.current !== result.file_hash) {
      simulatedFileHashRef.current = null;
    }
    setSimReport(null);
    setSimBadge({
      status: wasSimForFile ? 'stale' : 'not_simulated',
      label: wasSimForFile ? 'Stale (needs re-simulation)' : 'Not simulated for the current project state',
      variant_id: activeVariantId,
      step_state_hash: '',
      saved_state_hash: '',
      simulator_version: '',
      assumptions: [],
    });
    setSimJob(null);
  }, [result?.file_hash, result?.tree, result?.settings, activeSteps, sequenceSource, activeVariantId]);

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
        simulatedFileHashRef.current = result.file_hash;
        const repRes = await fetch(`/api/jobs/${job.job_id}/simulate-report`);
        let loadedRep: SimulationReport | null = null;
        if (repRes.ok) {
          loadedRep = await repRes.json();
          setSimReport(loadedRep);
        }
        const badgeQuery = activeVariantId ? `?variant_id=${encodeURIComponent(activeVariantId)}` : '';
        const badgeRes = await fetch(`/api/project/${result.file_hash}/simulation-badge${badgeQuery}`);
        if (badgeRes.ok) {
          const bData: SimulationBadge = await badgeRes.json();
          let resolvedBadge = bData;
          if (bData.status === 'not_simulated' && loadedRep) {
            const unchk = loadedRep.unchecked_items?.length ?? 0;
            const ok = loadedRep.verdict === 'green' || loadedRep.verdict === 'amber';
            resolvedBadge = {
              status: ok ? (unchk > 0 ? 'passed_with_unchecked' : 'passed') : 'failed',
              label: ok
                ? unchk > 0
                  ? `Passed with ${unchk} unchecked`
                  : 'Passed (modelled checks)'
                : `Failed (${loadedRep.red_count} blocking)`,
              variant_id: activeVariantId,
              step_state_hash: loadedRep.step_state_hash,
              saved_state_hash: '',
              simulator_version: loadedRep.simulator_version,
              assumptions: loadedRep.assumptions ?? [],
              unchecked_items: loadedRep.unchecked_items ?? [],
            };
          }
          setSimBadge(resolvedBadge);
          if (activeVariantId) {
            onBadgeUpdated?.(activeVariantId, resolvedBadge);
          }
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
    simulatedFileHashRef,
    handleCancelSimulation,
    handleRunSimulation,
  };
}
