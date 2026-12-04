import type {
  AssemblyNode,
  AssemblyStep,
  ProjectSettings,
  StepConfig,
  StepPart,
} from '../types';

export function makeDefaultStepConfig(settings?: ProjectSettings | null): StepConfig {
  return {
    custom_notes: false,
    auto_title: null,
    auto_notes: null,
    explode_factor: 1.0,
    auto_spacing: true,
    previous_parts_mode: 'grey',
    base_part_always_visible: true,
    new_parts_color: '#1657B4',
    show_arrows: true,
    show_labels: true,
    label_style: 'pill',
    show_edges: true,
    quadrant: 'iso_ne',
    camera_state: null,
    lock_camera: settings?.lock_camera ?? false,
    auto_fit_bounds: true,
    show_parts_table: true,
    show_notes: true,
    show_legend: true,
    show_title_block: true,
    stamp: 'PRELIMINARY',
    table_columns: ['part_no', 'qty', 'step_name'],
    paper_size: settings?.page_size ?? 'A3',
    orientation: 'landscape',
    view_zoom: 1.0,
    sheet_numbering: 'sequence',
  };
}

export function generateStepId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `step-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function ensureStepIds(
  steps: AssemblyStep[],
  settings?: ProjectSettings | null
): AssemblyStep[] {
  const seen = new Set<string>();
  return steps.map((st, idx) => {
    let sid = st.step_id;
    if (!sid || seen.has(sid)) {
      sid = generateStepId();
    }
    seen.add(sid);
    const cfg = st.config
      ? { ...makeDefaultStepConfig(settings), ...st.config }
      : makeDefaultStepConfig(settings);
    const parts = st.parts.map((p) => ({
      ...p,
      auto_remove_dir: p.auto_remove_dir ?? ([...p.remove_dir] as [number, number, number]),
      auto_explode_dist: p.auto_explode_dist ?? p.explode_dist,
    }));
    return {
      ...st,
      step_id: sid,
      step_number: idx + 1,
      config: {
        ...cfg,
        auto_title: cfg.auto_title ?? st.title,
        auto_notes: cfg.auto_notes ?? st.notes,
      },
      parts,
    };
  });
}

export function findStepIndexById(
  steps: AssemblyStep[],
  stepId: string | null | undefined
): number {
  if (!stepId) return -1;
  return steps.findIndex((s) => s.step_id === stepId);
}

export function findStepById(
  steps: AssemblyStep[],
  stepId: string | null | undefined
): AssemblyStep | null {
  const idx = findStepIndexById(steps, stepId);
  return idx >= 0 ? steps[idx] : null;
}

export function updateStepById(
  steps: AssemblyStep[],
  stepId: string,
  updater: (step: AssemblyStep) => AssemblyStep
): AssemblyStep[] {
  return steps.map((s) => (s.step_id === stepId ? updater(s) : s));
}

export function computeModelDiagonal(tree?: AssemblyNode | null): number {
  if (!tree?.bbox) return 1000;
  const dx = tree.bbox.max[0] - tree.bbox.min[0];
  const dy = tree.bbox.max[1] - tree.bbox.min[1];
  const dz = tree.bbox.max[2] - tree.bbox.min[2];
  const diag = Math.hypot(dx, dy, dz);
  return diag > 1e-3 ? diag : 1000;
}

export function getEffectivePartDirection(part: StepPart): [number, number, number] {
  const d = part.custom_dir ?? part.remove_dir;
  const len = Math.hypot(d[0], d[1], d[2]);
  if (len < 1e-6) return [0, 1, 0];
  return [d[0] / len, d[1] / len, d[2] / len];
}

export function getEffectivePartDistance(
  part: StepPart,
  modelDiagonal: number,
  explodeFactor: number
): number {
  const base =
    part.explode_dist_ratio !== null && part.explode_dist_ratio !== undefined
      ? part.explode_dist_ratio * modelDiagonal
      : part.explode_dist;
  return base * explodeFactor;
}

export type CopyCategory = 'display' | 'camera' | 'sheet' | 'explode';

export function copyStepConfigFields(
  src: StepConfig,
  dst: StepConfig,
  categories: CopyCategory[]
): StepConfig {
  const next = { ...dst };
  if (categories.includes('explode')) {
    next.explode_factor = src.explode_factor;
    next.auto_spacing = src.auto_spacing;
  }
  if (categories.includes('display')) {
    next.previous_parts_mode = src.previous_parts_mode;
    next.base_part_always_visible = src.base_part_always_visible;
    next.new_parts_color = src.new_parts_color;
    next.show_arrows = src.show_arrows;
    next.show_labels = src.show_labels;
    next.label_style = src.label_style;
    next.show_edges = src.show_edges;
  }
  if (categories.includes('camera')) {
    next.quadrant = src.quadrant;
    next.camera_state = src.camera_state ? { ...src.camera_state } : null;
    next.lock_camera = src.lock_camera;
    next.auto_fit_bounds = src.auto_fit_bounds;
  }
  if (categories.includes('sheet')) {
    next.show_parts_table = src.show_parts_table;
    next.show_notes = src.show_notes;
    next.show_legend = src.show_legend;
    next.show_title_block = src.show_title_block;
    next.stamp = src.stamp;
    next.table_columns = [...src.table_columns];
    next.paper_size = src.paper_size;
    next.orientation = src.orientation;
    next.view_zoom = src.view_zoom;
    next.sheet_numbering = src.sheet_numbering;
  }
  return next;
}

export interface StepWarning {
  code: 'overlapping_labels' | 'outside_frame';
  message: string;
}

export function computeStepWarnings(
  step: AssemblyStep,
  modelDiagonal: number
): StepWarning[] {
  const warnings: StepWarning[] = [];
  const cfg = step.config;
  const explodeFactor = cfg?.explode_factor ?? 1.0;

  if (cfg?.show_labels !== false && step.parts.length >= 2) {
    const minSep = modelDiagonal * 0.03;
    const positions = step.parts.map((p) => {
      const dir = getEffectivePartDirection(p);
      const dist = getEffectivePartDistance(p, modelDiagonal, explodeFactor);
      return [
        p.center[0] + dir[0] * dist,
        p.center[1] + dir[1] * dist,
        p.center[2] + dir[2] * dist,
      ];
    });
    let overlap = false;
    for (let i = 0; i < positions.length && !overlap; i++) {
      for (let j = i + 1; j < positions.length; j++) {
        const d = Math.hypot(
          positions[i][0] - positions[j][0],
          positions[i][1] - positions[j][1],
          positions[i][2] - positions[j][2]
        );
        if (d < minSep) {
          overlap = true;
          break;
        }
      }
    }
    if (overlap) {
      warnings.push({
        code: 'overlapping_labels',
        message: 'Some part labels are close together and may overlap.',
      });
    }
  }

  const maxAllowed = modelDiagonal * 2.5;
  const hasFarPart = step.parts.some(
    (p) => getEffectivePartDistance(p, modelDiagonal, explodeFactor) > maxAllowed
  );
  if (hasFarPart) {
    warnings.push({
      code: 'outside_frame',
      message: 'One or more parts have a large travel distance and may extend outside the frame.',
    });
  }

  return warnings;
}
