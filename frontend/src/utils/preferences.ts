import type { UnitChoice } from '../types';

const PREFS_KEY = 'step2asm.user_prefs.v1';

export interface UserPreferences {
  units: UnitChoice;
  page_size: 'A3' | 'A4';
  quality3d: 'low' | 'medium' | 'high';
  include_subassemblies: boolean;
  output_dir?: string;
}

const DEFAULT_PREFS: UserPreferences = {
  units: 'mm',
  page_size: 'A3',
  quality3d: 'medium',
  include_subassemblies: true,
};

export function loadUserPreferences(): UserPreferences {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return { ...DEFAULT_PREFS };
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_PREFS,
      ...parsed,
    };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function saveUserPreferences(patch: Partial<UserPreferences>): UserPreferences {
  const next = { ...loadUserPreferences(), ...patch };
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota errors
  }
  return next;
}
