import * as THREE from 'three';
import type { AssemblyNode, AssemblyStep } from '../../types';

export const COLOR_OVERVIEW = '#8FA9D0';
export const COLOR_BASE = '#8FA9D0';
export const COLOR_NEW = '#3F7CCB';
export const COLOR_PREV = '#B9BCC1';
export const COLOR_HOVER = '#E4572E';
export const COLOR_LOCATE = '#FDBA74';
export const COLOR_LOCATE_HALO = '#FB923C';
export const COLOR_LOCATE_EDGE = '#C2410C';
export const COLOR_ARROW = '#E4572E';
export const COLOR_EDGE = '#0B2A4A';
export const COLOR_GHOST = '#94A3B8';

export const SIM_VERDICT_COLORS: Record<'green' | 'amber' | 'red', string> = {
  green: '#16a34a',
  amber: '#d97706',
  red: '#dc2626',
};

export interface RecordViewState {
  enabled: boolean;
  sequencedLeafIds: Set<string>;
  justAddedLeafIds: Set<string>;
  highlightedLeafIds: Set<string>;
  hiddenLeafIds: Set<string>;
  isolatedLeafIds: Set<string> | null;
  showGhosts: boolean;
  xrayMode: boolean;
  onRecordClick: (leafId: string) => void;
  onBoxSelectLeafIds: (leafIds: string[]) => void;
}

export interface BuildPlaybackState {
  enabled: boolean;
  mode: 'part' | 'step';
  cursor: number;
  steps: AssemblyStep[];
  isPlaying: boolean;
  showArrows: boolean;
  showLabels: boolean;
  autoFrame: boolean;
  colorByVerdict?: boolean;
  simVerdictByUnitId?: Record<string, 'green' | 'amber' | 'red'>;
  toolConeByUnitId?: Record<string, { start_offset: number[]; end_offset: number[]; length_mm: number }>;
}

export interface MeshAsset {
  geometry: THREE.BufferGeometry;
  edges: THREE.EdgesGeometry;
}

export interface InstanceRenderItem {
  node: AssemblyNode;
  matrix: THREE.Matrix4;
  color: string;
  opacity: number;
}

export interface ArrowSpec {
  id: string;
  start: [number, number, number];
  end: [number, number, number];
  dir: [number, number, number];
}
