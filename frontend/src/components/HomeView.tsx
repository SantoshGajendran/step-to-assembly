import React from 'react';
import { FolderClock, Search, Trash2, Upload } from 'lucide-react';
import type { ProjectSummary } from '../types';

export interface HomeViewProps {
  recentProjects: ProjectSummary[];
  filteredRecentProjects: ProjectSummary[];
  projectFilter: string;
  onFilterChange: (q: string) => void;
  onChooseFile: () => void;
  onLoadSample: () => void;
  onRefreshProjects: () => void;
  onOpenRecent: (fileHash: string) => void;
  onDeleteRecent: (fileHash: string) => void;
}

export const HomeView: React.FC<HomeViewProps> = ({
  recentProjects,
  filteredRecentProjects,
  projectFilter,
  onFilterChange,
  onChooseFile,
  onLoadSample,
  onRefreshProjects,
  onOpenRecent,
  onDeleteRecent,
}) => (
  <div className="home-page w-full h-full overflow-auto p-6 sm:p-8">
    <div className="home-page-content max-w-5xl mx-auto space-y-6">
      <div className="home-page-heading">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-[#3F7CCB]">STEP-to-Assembly</p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#0B2A4A]">Build clear assembly instructions</h1>
          <p className="mt-1 text-sm text-slate-600">Import a STEP assembly or continue a recent project.</p>
        </div>
      </div>

      <div className="home-import-card bg-white border border-slate-200 rounded-xl p-6 shadow-sm transition-colors">
        <div className="flex flex-col md:flex-row items-center justify-between gap-6">
          <button
            type="button"
            onClick={onChooseFile}
            className="flex-1 flex items-center gap-4 text-left cursor-pointer group"
            data-testid="import-dropzone"
          >
            <div className="w-12 h-12 rounded-xl bg-sky-50 border border-sky-200 flex items-center justify-center shrink-0 group-hover:bg-sky-100 transition-colors">
              <Upload size={22} className="text-[#3F7CCB]" />
            </div>
            <div>
              <div className="text-sm font-bold text-[#0B2A4A] group-hover:text-[#3F7CCB] transition-colors">
                Import a STEP assembly
              </div>
              <div className="text-xs text-slate-500 mt-1">
                Drop a .step, .stp, or .stepasm file here, or choose it from your device.
              </div>
            </div>
          </button>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={onChooseFile}
              className="px-3.5 py-2 rounded-lg bg-[#0B2A4A] hover:bg-[#133b66] text-white text-xs font-semibold cursor-pointer shadow-sm"
              data-testid="choose-step-file"
            >
              Choose File
            </button>
            <button
              type="button"
              onClick={onLoadSample}
              className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-[#0B2A4A] text-xs font-semibold cursor-pointer"
              data-testid="load-sample-assembly"
            >
              Try sample
            </button>
          </div>
        </div>
      </div>

      <section className="home-projects-section">
        <div className="flex items-center justify-between gap-3 mb-3 flex-wrap">
          <h2 className="text-xs font-bold uppercase tracking-wide text-slate-600 flex items-center gap-1.5">
            <FolderClock size={14} />
            Recent projects <span className="font-normal normal-case">({recentProjects.length})</span>
          </h2>
          <div className="flex items-center gap-2">
            {recentProjects.length > 0 && (
              <div className="relative">
                <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={projectFilter}
                  onChange={(e) => onFilterChange(e.target.value)}
                  placeholder="Filter projects..."
                  className="pl-7 pr-2.5 py-1 rounded-md border border-slate-300 bg-white text-xs text-slate-700 w-48 focus:outline-none focus:border-[#3F7CCB]"
                />
              </div>
            )}
            <button
              type="button"
              onClick={onRefreshProjects}
              className="text-xs font-semibold text-[#3F7CCB] hover:underline px-1.5 py-1 cursor-pointer"
            >
              Refresh
            </button>
          </div>
        </div>

        {recentProjects.length === 0 ? (
          <div className="home-empty-state">
            <strong>No projects yet</strong>
            <span>Import a STEP assembly above or try the sample to get started.</span>
          </div>
        ) : filteredRecentProjects.length === 0 ? (
          <div className="home-empty-state">
            <strong>No matching projects</strong>
            <span>Try another project name or source filename.</span>
            <button type="button" onClick={() => onFilterChange('')}>
              Clear search
            </button>
          </div>
        ) : (
          <div className="home-project-grid">
            {filteredRecentProjects.map((p) => (
              <div key={p.file_hash} className="home-project-card">
                <div className="home-project-thumbnail">
                  {p.thumb_url ? (
                    <img
                      src={p.thumb_url}
                      alt={p.assembly_name}
                      className="w-full h-full object-contain bg-white"
                    />
                  ) : (
                    <div className="flex flex-col items-center gap-1 text-slate-300">
                      <svg width="44" height="44" viewBox="0 0 48 48" fill="none" aria-hidden="true">
                        <path d="M24 6L40 15V33L24 42L8 33V15L24 6Z" stroke="currentColor" strokeWidth="2" />
                        <path
                          d="M24 6V24M24 24L40 15M24 24L8 15M24 24V42"
                          stroke="currentColor"
                          strokeWidth="1.5"
                          strokeDasharray="3 2"
                        />
                      </svg>
                      <span className="text-[10px] font-medium text-slate-400">Open to generate preview</span>
                    </div>
                  )}
                </div>
                <div className="p-3 flex-1 flex flex-col justify-between gap-2.5 text-xs">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="font-bold text-[#0B2A4A] truncate" title={p.assembly_name}>
                        {p.assembly_name}
                      </div>
                      {p.updated_at && (
                        <span className="text-[10px] text-slate-400 shrink-0">
                          {new Date(p.updated_at).toLocaleDateString()}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-500 truncate mt-0.5">{p.filename}</div>
                    <div className="text-[10px] text-slate-600 mt-1.5 flex items-center gap-1.5 flex-wrap">
                      <span className="px-1.5 py-0.5 rounded bg-slate-100 font-medium">
                        {p.total_instances} parts
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-100 font-medium">
                        {p.subassembly_count} subs
                      </span>
                      {p.recorded_step_count > 0 && (
                        <span className="px-1.5 py-0.5 rounded bg-sky-50 text-[#0B2A4A] font-semibold border border-sky-200">
                          {p.recorded_step_count} rec steps
                        </span>
                      )}
                      {p.has_draft && (
                        <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-semibold">
                          Draft
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center justify-between pt-2 border-t border-slate-100">
                    <button
                      type="button"
                      onClick={() => onOpenRecent(p.file_hash)}
                      className="px-3 py-1 rounded-md bg-[#0B2A4A] hover:bg-[#133b66] text-white text-[11px] font-semibold cursor-pointer"
                      data-testid={`open-project-${p.file_hash}`}
                    >
                      {p.has_draft ? 'Resume draft' : 'Open project'}
                    </button>
                    <details className="project-card-menu">
                      <summary aria-label={`More actions for ${p.assembly_name}`}>More</summary>
                      <button type="button" onClick={() => onDeleteRecent(p.file_hash)}>
                        <Trash2 size={13} /> Remove from recent
                      </button>
                    </details>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  </div>
);
