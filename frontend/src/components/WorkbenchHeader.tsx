import React from 'react';
import {
  Box,
  ChevronDown,
  FileDown,
  FolderClock,
  RotateCcw,
  Save,
  Settings,
  Trash2,
} from 'lucide-react';
import type { ImportResult } from '../types';

export interface WorkbenchHeaderProps {
  result: ImportResult | null;
  activeStepCount: number;
  saveMsg: string | null;
  dirty: boolean;
  advancedMode: boolean;
  onReturnToProjects: () => void;
  onSaveProject: () => void;
  onOpenSettings: () => void;
  onToggleAdvancedMode: () => void;
  onResetToAutoBaseline: () => void;
  onResetProject: () => void;
  onOpenExportModal: () => void;
}

export const WorkbenchHeader: React.FC<WorkbenchHeaderProps> = ({
  result,
  activeStepCount,
  saveMsg,
  dirty,
  advancedMode,
  onReturnToProjects,
  onSaveProject,
  onOpenSettings,
  onToggleAdvancedMode,
  onResetToAutoBaseline,
  onResetProject,
  onOpenExportModal,
}) => (
  <header className="app-header min-h-12 bg-[#0B2A4A] text-white px-3 py-1 flex flex-nowrap items-center justify-between gap-2 shrink-0 shadow-sm">
    <div className="flex items-center gap-2.5 min-w-0">
      <div className="flex items-center gap-2 shrink-0">
        <div className="w-6 h-6 rounded-md bg-white/15 flex items-center justify-center">
          <Box size={14} className="text-sky-300" />
        </div>
        <span className="font-bold text-sm tracking-wide">STEP-to-Assembly</span>
      </div>
      {result && (
        <span className="text-xs px-2.5 py-0.5 rounded-full bg-white/10 border border-white/15 text-slate-100 truncate max-w-xs">
          {result.assembly_name} • {result.total_instances} parts • {activeStepCount} steps
        </span>
      )}
      {saveMsg && (
        <span className="text-[11px] px-2.5 py-0.5 rounded-full bg-emerald-500 text-white font-semibold shadow-sm shrink-0">
          {saveMsg}
        </span>
      )}
    </div>
    <div className="app-header-actions flex items-center gap-1.5 flex-nowrap min-w-0">
      {result && (
        <>
          <button
            type="button"
            onClick={onReturnToProjects}
            className="px-2.5 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
            title="Recent Projects"
          >
            <FolderClock size={13} />
            Projects
          </button>
          <button
            type="button"
            onClick={onSaveProject}
            className={`px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
              dirty ? 'bg-emerald-600 hover:bg-emerald-500 text-white' : 'bg-white/10 hover:bg-white/20'
            }`}
          >
            <Save size={13} />
            {dirty ? 'Save Edits*' : 'Save'}
          </button>
          <button
            type="button"
            onClick={onOpenSettings}
            className="px-2.5 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
            title="Project settings"
          >
            <Settings size={13} />
            Settings
          </button>
          <details className="app-header-menu">
            <summary aria-label="More project actions">
              More <ChevronDown size={12} />
            </summary>
            <div className="app-header-menu-panel">
              <button
                type="button"
                data-testid="workbench-mode-toggle"
                onClick={onToggleAdvancedMode}
                title="Toggle Simple vs. Advanced workbench controls"
              >
                {advancedMode ? 'Use Simple controls' : 'Use Advanced controls'}
              </button>
              <button
                type="button"
                onClick={onResetToAutoBaseline}
                title="Restore baseline Auto sequence (undoable with Ctrl+Z)"
              >
                <RotateCcw size={14} /> Reset to Auto Baseline
              </button>
              <button
                type="button"
                onClick={onResetProject}
                className="danger"
                title="Reset full project (deletes project.json & custom settings)"
              >
                <Trash2 size={14} /> Reset Full Project
              </button>
            </div>
          </details>
          <button
            type="button"
            onClick={onOpenExportModal}
            className="px-2.5 py-1.5 rounded-md bg-[#E4572E] hover:bg-[#cc4a23] text-xs font-semibold flex items-center gap-1 cursor-pointer shadow-sm transition-colors"
          >
            <FileDown size={13} />
            Export PDF
          </button>
        </>
      )}
    </div>
  </header>
);
