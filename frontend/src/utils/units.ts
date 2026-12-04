import type { UnitChoice } from '../types';

export const UNIT_SCALE: Record<UnitChoice, number> = {
  mm: 1.0,
  inch: 1.0 / 25.4,
  m: 0.001,
};

export function toDisplayUnits(mmVal: number, units: UnitChoice): number {
  return mmVal * (UNIT_SCALE[units] ?? 1.0);
}

export function fromDisplayUnits(displayVal: number, units: UnitChoice): number {
  const factor = UNIT_SCALE[units] ?? 1.0;
  return factor > 0 ? displayVal / factor : displayVal;
}

export function formatDim(mmVal: number, units: UnitChoice): string {
  const v = toDisplayUnits(mmVal, units);
  if (units === 'inch') return `${v.toFixed(2)} in`;
  if (units === 'm') return `${v.toFixed(3)} m`;
  return `${Math.round(v)} mm`;
}
