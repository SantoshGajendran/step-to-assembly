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
import { pluralize } from '../utils/format';
import { DropdownMenu, DropdownMenuItem } from './ui';

export interface WorkbenchHeaderProps {
  result: ImportResult | null;
  activeStepCount: number;
  saveMsg: string | null;
  dirty: boolean;
  onReturnToProjects: () => void;
  onSaveProject: () => void;
  onOpenSettings: () => void;
  onResetToAutoBaseline: () => void;
  onResetProject: () => void;
  onOpenExportModal: () => void;
}

export const WorkbenchHeader: React.FC<WorkbenchHeaderProps> = ({
  result,
  activeStepCount,
  saveMsg,
  dirty,
  onReturnToProjects,
  onSaveProject,
  onOpenSettings,
  onResetToAutoBaseline,
  onResetProject,
  onOpenExportModal,
}) => {
  const canExport = activeStepCount > 0;
  return (
    <header className="app-header min-h-12 bg-[var(--color-brand)] text-white px-3 py-1 flex flex-nowrap items-center justify-between gap-2 shrink-0 shadow-sm">
      <div className="flex items-center gap-2.5 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <div className="w-6 h-6 rounded-md bg-white/15 flex items-center justify-center">
            <Box size={14} className="text-sky-300" aria-hidden="true" />
          </div>
          <span className="font-bold text-sm tracking-wide">STEP-to-Assembly</span>
        </div>
        {result && (
          <span className="text-xs px-2.5 py-0.5 rounded-full bg-white/10 border border-white/15 text-slate-100 truncate max-w-xs">
            {result.assembly_name} • {pluralize(result.total_instances, 'part')} •{' '}
            {pluralize(activeStepCount, 'step')}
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
              title="Back to recent projects"
            >
              <FolderClock size={13} aria-hidden="true" />
              Projects
            </button>
            <button
              type="button"
              onClick={onSaveProject}
              className={`px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors ${
                dirty ? 'bg-emerald-600 hover:bg-emerald-500 text-white' : 'bg-white/10 hover:bg-white/20'
              }`}
              title={dirty ? 'Save unsaved changes' : 'All changes saved'}
            >
              <Save size={13} aria-hidden="true" />
              {dirty ? 'Save changes' : 'Saved'}
            </button>
            <button
              type="button"
              onClick={onOpenSettings}
              className="px-2.5 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors"
              title="Project settings"
            >
              <Settings size={13} aria-hidden="true" />
              Settings
            </button>
            <DropdownMenu
              align="right"
              direction="down"
              triggerAriaLabel="More project actions"
              triggerTitle="More actions"
              triggerClassName="px-2.5 py-1.5 rounded-md bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1 cursor-pointer transition-colors text-white"
              trigger={
                <>
                  More <ChevronDown size={12} aria-hidden="true" />
                </>
              }
            >
              {({ close }) => (
                <>
                  <DropdownMenuItem
                    icon={<RotateCcw size={14} />}
                    title="Restore automatic steps (can undo with Ctrl+Z)"
                    onClick={() => {
                      close();
                      onResetToAutoBaseline();
                    }}
                  >
                    Reset steps
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    danger
                    icon={<Trash2 size={14} />}
                    title="Delete saved project settings and steps"
                    onClick={() => {
                      close();
                      onResetProject();
                    }}
                  >
                    Reset project
                  </DropdownMenuItem>
                </>
              )}
            </DropdownMenu>
            <button
              type="button"
              onClick={onOpenExportModal}
              disabled={!canExport}
              title={canExport ? 'Export assembly instructions as PDF' : 'Create at least one step before exporting'}
              className={`px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 shadow-sm transition-colors ${
                canExport
                  ? 'bg-[#E4572E] hover:bg-[#cc4a23] text-white cursor-pointer'
                  : 'bg-white/15 text-white/50 cursor-not-allowed'
              }`}
            >
              <FileDown size={13} aria-hidden="true" />
              Export PDF
            </button>
          </>
        )}
      </div>
    </header>
  );
};
