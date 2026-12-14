import type { SequenceStrategyChoice, CategoryProfileChoice } from '../types';

/**
 * Single source of truth for all sequencing strategies.
 * Used by Project Settings, StrategyConfigBar, StepListEditor, and any other UI.
 */
export const SEQUENCE_STRATEGIES: ReadonlyArray<{
  value: SequenceStrategyChoice;
  label: string;
  isAdvanced: boolean;
}> = [
  { value: 'auto', label: 'Auto (Best)', isAdvanced: false },
  { value: 'outside_in', label: 'Outside-In (Reverse Disassembly)', isAdvanced: false },
  { value: 'bottom_up', label: 'Bottom-Up', isAdvanced: false },
  { value: 'exposure_peel', label: 'Exposure Peel', isAdvanced: false },
  { value: 'line_sweep', label: 'Line Sweep', isAdvanced: false },
  { value: 'inside_out', label: 'Inside-Out', isAdvanced: true },
  { value: 'subassembly_first', label: 'Sub-assembly First', isAdvanced: true },
  { value: 'axial_stack', label: 'Axial Stack', isAdvanced: true },
  { value: 'beam', label: 'Beam Search', isAdvanced: true },
  { value: 'mounting_tree_dfs', label: 'Mounting Tree (DFS)', isAdvanced: true },
  { value: 'mounting_tree_bfs', label: 'Mounting Tree (BFS)', isAdvanced: true },
];

/**
 * Get all strategy values (for validation, selects, etc.)
 */
export const ALL_STRATEGY_VALUES: SequenceStrategyChoice[] = SEQUENCE_STRATEGIES.map((s) => s.value);

/**
 * Get basic (non-advanced) strategy values
 */
export const BASIC_STRATEGY_VALUES: SequenceStrategyChoice[] = SEQUENCE_STRATEGIES
  .filter((s) => !s.isAdvanced)
  .map((s) => s.value);

/**
 * Get advanced strategy values
 */
export const ADVANCED_STRATEGY_VALUES: SequenceStrategyChoice[] = SEQUENCE_STRATEGIES
  .filter((s) => s.isAdvanced)
  .map((s) => s.value);

/**
 * Get strategy label by value
 */
export function getStrategyLabel(value: SequenceStrategyChoice): string {
  const found = SEQUENCE_STRATEGIES.find((s) => s.value === value);
  return found?.label ?? value;
}

/**
 * Check if a strategy is advanced
 */
export function isAdvancedStrategy(value: SequenceStrategyChoice): boolean {
  const found = SEQUENCE_STRATEGIES.find((s) => s.value === value);
  return found?.isAdvanced ?? false;
}

/**
 * Category profiles (assembly domain profiles)
 */
export const CATEGORY_PROFILES: ReadonlyArray<{
  value: CategoryProfileChoice;
  label: string;
}> = [
  { value: 'generic', label: 'General Assembly' },
  { value: 'enclosure', label: 'Cabinet / Enclosure' },
  { value: 'mechanical_frame', label: 'Mechanical Frame' },
  { value: 'electrical_panel', label: 'Electrical Panel' },
];

export const ALL_PROFILE_VALUES: CategoryProfileChoice[] = CATEGORY_PROFILES.map((p) => p.value);

export function getProfileLabel(value: CategoryProfileChoice): string {
  const found = CATEGORY_PROFILES.find((p) => p.value === value);
  return found?.label ?? value;
}

/**
 * Fastener order options
 */
export const FASTENER_ORDER_OPTIONS: ReadonlyArray<{
  value: 'after_host' | 'batch_end';
  label: string;
}> = [
  { value: 'after_host', label: 'After Each Host Part' },
  { value: 'batch_end', label: 'At the End of Each Group' },
];

/**
 * Line axis options for line_sweep strategy
 */
export const LINE_AXIS_OPTIONS: ReadonlyArray<{
  value: '+X' | '-X' | '+Y' | '-Y' | '+Z' | '-Z' | null;
  label: string;
}> = [
  { value: null, label: 'Auto' },
  { value: '+X', label: '+X' },
  { value: '-X', label: '-X' },
  { value: '+Y', label: '+Y' },
  { value: '-Y', label: '-Y' },
  { value: '+Z', label: '+Z' },
  { value: '-Z', label: '-Z' },
];

/**
 * Auto-record granularity options
 */
export const AUTO_GRANULARITY_OPTIONS: ReadonlyArray<{
  value: 'units' | 'leaves';
  label: string;
}> = [
  { value: 'units', label: 'Sub-assemblies + Loose Parts' },
  { value: 'leaves', label: 'Individual Parts' },
];

/**
 * Default strategy (used when no preference is set)
 */
export const DEFAULT_STRATEGY: SequenceStrategyChoice = 'auto';

/**
 * Default category profile
 */
export const DEFAULT_PROFILE: CategoryProfileChoice = 'generic';