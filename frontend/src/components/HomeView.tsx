import React from 'react';
import {
  Box,
  FolderClock,
  MoreHorizontal,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from 'lucide-react';
import type { ProjectSummary } from '../types';
import { formatDate, pluralize } from '../utils/format';
import { Badge, Button, DropdownMenu, DropdownMenuItem, Input } from './ui';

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
    <div className="home-page-content max-w-5xl mx-auto">
      <div className="home-page-heading">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--color-brand)]">
            Assembly projects
          </h1>
          <p className="mt-1 text-sm text-[var(--color-text-subtle)]">
            Upload a file or open a saved project to build step-by-step instructions.
          </p>
        </div>
      </div>

      <div className="home-import-card p-6">
        <div className="flex flex-col md:flex-row items-center justify-between gap-6">
          <button
            type="button"
            onClick={onChooseFile}
            className="flex-1 flex items-center gap-4 text-left cursor-pointer group"
            data-testid="import-dropzone"
          >
            <div className="w-12 h-12 rounded-xl bg-[var(--color-accent-soft)] border border-[var(--color-accent-border)] flex items-center justify-center shrink-0 group-hover:bg-sky-100 transition-colors">
              <Upload size={22} className="text-[var(--color-accent)]" aria-hidden="true" />
            </div>
            <div>
              <div className="text-sm font-bold text-[var(--color-brand)] group-hover:text-[var(--color-accent)] transition-colors">
                Upload a file
              </div>
              <div className="text-xs text-[var(--color-text-subtle)] mt-1">
                Drag and drop a .step, .stp, or .stepasm file here, or choose one from your device.
              </div>
            </div>
          </button>
          <div className="flex items-center gap-2 shrink-0">
            <Button
              variant="primary"
              onClick={onChooseFile}
              data-testid="choose-step-file"
            >
              Upload file
            </Button>
            <Button
              variant="secondary"
              onClick={onLoadSample}
              data-testid="load-sample-assembly"
            >
              Open sample
            </Button>
          </div>
        </div>
      </div>

      <section className="home-projects-section">
        <div className="flex items-center justify-between gap-3 mb-3 flex-wrap">
          <h2 className="text-xs font-bold uppercase tracking-wide text-[var(--color-text-muted)] flex items-center gap-1.5">
            <FolderClock size={14} aria-hidden="true" />
            Recent projects{' '}
            <span className="font-normal normal-case">({recentProjects.length})</span>
          </h2>
          <div className="flex items-center gap-2">
            {recentProjects.length > 0 && (
              <Input
                value={projectFilter}
                onChange={(e) => onFilterChange(e.target.value)}
                onClear={() => onFilterChange('')}
                clearLabel="Clear search"
                aria-label="Search projects"
                placeholder="Search projects..."
                leftIcon={<Search size={13} />}
                containerClassName="w-52"
              />
            )}
            <Button
              variant="ghost"
              size="sm"
              leftIcon={<RefreshCw size={13} aria-hidden="true" />}
              onClick={onRefreshProjects}
            >
              Refresh
            </Button>
          </div>
        </div>

        {recentProjects.length === 0 ? (
          <div className="home-empty-state">
            <strong>No projects yet</strong>
            <span>Upload a file above or open the sample to get started.</span>
          </div>
        ) : filteredRecentProjects.length === 0 ? (
          <div className="home-empty-state">
            <strong>No matching projects</strong>
            <span>Try another project name or file name.</span>
            <button type="button" onClick={() => onFilterChange('')}>
              Clear search
            </button>
          </div>
        ) : (
          <div className="home-project-grid">
            {filteredRecentProjects.map((p) => {
              const formattedDate = p.updated_at ? formatDate(p.updated_at) : '';
              return (
                <div key={p.file_hash} className="home-project-card">
                  <button
                    type="button"
                    onClick={() => onOpenRecent(p.file_hash)}
                    className="home-project-thumbnail"
                    aria-label={`Open ${p.assembly_name}`}
                  >
                    {p.thumb_url ? (
                      <img src={p.thumb_url} alt={p.assembly_name} />
                    ) : (
                      <div className="flex flex-col items-center gap-1.5 text-slate-300">
                        <Box size={34} strokeWidth={1.5} aria-hidden="true" />
                        <span className="text-[11px] font-medium text-[var(--color-text-subtle)]">
                          No preview yet
                        </span>
                      </div>
                    )}
                  </button>

                  <div className="p-3.5 flex-1 flex flex-col justify-between gap-3 text-xs">
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => onOpenRecent(p.file_hash)}
                          className="font-bold text-[var(--color-brand)] hover:text-[var(--color-accent)] truncate text-left cursor-pointer transition-colors"
                          title={p.assembly_name}
                        >
                          {p.assembly_name}
                        </button>
                        {formattedDate && (
                          <span
                            className="text-[11px] text-[var(--color-text-subtle)] shrink-0"
                            title={formattedDate}
                          >
                            {formattedDate}
                          </span>
                        )}
                      </div>
                      <div
                        className="text-[11px] text-[var(--color-text-subtle)] truncate mt-0.5"
                        title={p.filename}
                      >
                        {p.filename}
                      </div>
                      <div className="mt-2 flex items-center gap-1.5 flex-wrap">
                        <Badge>{pluralize(p.total_instances, 'part')}</Badge>
                        <Badge>{pluralize(p.subassembly_count, 'subassembly', 'subassemblies')}</Badge>
                        {p.recorded_step_count > 0 && (
                          <Badge tone="info">{pluralize(p.recorded_step_count, 'step')}</Badge>
                        )}
                        {p.has_draft && <Badge tone="warning">Draft</Badge>}
                      </div>
                    </div>

                    <div className="flex items-center justify-between pt-2.5 border-t border-[var(--color-border)]">
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => onOpenRecent(p.file_hash)}
                        data-testid={`open-project-${p.file_hash}`}
                      >
                        {p.has_draft ? 'Resume' : 'Open'}
                      </Button>

                      <DropdownMenu
                        align="right"
                        direction="down"
                        triggerAriaLabel={`More options for ${p.assembly_name}`}
                        triggerTitle="More options"
                        triggerClassName="ui-btn ui-btn-ghost ui-btn-sm px-2"
                        trigger={<MoreHorizontal size={16} aria-hidden="true" />}
                      >
                        {({ close }) => (
                          <DropdownMenuItem
                            danger
                            icon={<Trash2 size={14} />}
                            onClick={() => {
                              close();
                              onDeleteRecent(p.file_hash);
                            }}
                          >
                            Move to trash
                          </DropdownMenuItem>
                        )}
                      </DropdownMenu>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  </div>
);
