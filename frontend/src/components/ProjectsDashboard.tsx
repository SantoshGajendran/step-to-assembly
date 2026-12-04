import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  ArrowRight,
  CheckCircle2,
  Clock,
  Copy,
  Edit3,
  ExternalLink,
  FileBox,
  FolderOpen,
  FolderSearch,
  Grid,
  History,
  List,
  Moon,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Sun,
  Tag,
  Trash2,
  Upload,
  X,
} from 'lucide-react';

export interface DashboardProject {
  id: string;
  name: string;
  file_path: string;
  state: 'New' | 'Edited' | 'Exported' | 'Needs review' | 'Missing' | 'Archived';
  source_step_name: string;
  source_sha256: string;
  source_file_hash: string;
  created_at: string;
  modified_at: string;
  last_opened_at: string | null;
  last_exported_at: string | null;
  outdated_export: boolean;
  step_count: number;
  part_count: number;
  sequenced_percent: number;
  unresolved_count: number;
  save_count: number;
  thumbnail_path: string | null;
  tags: string[];
  notes: string;
  is_archived: boolean;
  trashed_at: string | null;
  file_size_bytes: number;
  exports?: Array<{
    id: string;
    export_type: string;
    file_path: string;
    exported_at: string;
    is_outdated: boolean;
  }>;
  activities?: Array<{
    id: string;
    action: string;
    detail: string;
    created_at: string;
  }>;
}

export interface DashboardSummary {
  total_projects: number;
  edited_today: number;
  needing_review: number;
  total_exports: number;
  storage_bytes: number;
  recent_activity: Array<{
    id: string;
    project_id: string;
    project_name: string;
    action: string;
    detail: string;
    created_at: string;
  }>;
}

const STATE_TABS = ['All', 'New', 'Edited', 'Exported', 'Needs review', 'Archived', 'Missing', 'Trash'] as const;

function StateBadge({ state }: { state: DashboardProject['state'] }) {
  const map: Record<DashboardProject['state'], { cls: string; icon: React.ReactNode }> = {
    New: { cls: 'bg-sky-100 text-sky-800 border-sky-200', icon: <Sparkles size={10} /> },
    Edited: { cls: 'bg-amber-100 text-amber-900 border-amber-200', icon: <Edit3 size={10} /> },
    Exported: { cls: 'bg-emerald-100 text-emerald-800 border-emerald-200', icon: <CheckCircle2 size={10} /> },
    'Needs review': { cls: 'bg-orange-100 text-orange-900 border-orange-300', icon: <AlertTriangle size={10} /> },
    Missing: { cls: 'bg-red-100 text-red-800 border-red-300', icon: <AlertTriangle size={10} /> },
    Archived: { cls: 'bg-slate-200 text-slate-700 border-slate-300', icon: <Archive size={10} /> },
  };
  const cfg = map[state] ?? map.New;
  return (
    <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-bold ${cfg.cls}`}>
      {cfg.icon}
      {state}
    </span>
  );
}

function fmtDate(iso: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function fmtBytes(b: number): string {
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(1)} MB`;
}

export const ProjectsDashboard: React.FC<{
  onOpenProject: (filePath: string, readOnly?: boolean) => void;
  onNewFromStep: () => void;
  onUploadStep: (file: File) => void;
  onOpenModal: () => void;
  onLoadSample: () => void;
}> = ({ onOpenProject, onNewFromStep, onUploadStep, onOpenModal, onLoadSample }) => {
  const [projects, setProjects] = useState<DashboardProject[]>([]);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<DashboardProject | null>(null);

  const [stateTab, setStateTab] = useState<string>(() => localStorage.getItem('dash_tab') || 'All');
  const [search, setSearch] = useState<string>(() => localStorage.getItem('dash_search') || '');
  const [sortBy, setSortBy] = useState<string>(() => localStorage.getItem('dash_sort') || 'modified_at');
  const [dateRange, setDateRange] = useState<string>('all');
  const [tagFilter, setTagFilter] = useState<string>('all');
  const [viewMode, setViewMode] = useState<'grid' | 'list'>(() =>
    (localStorage.getItem('dash_view') as 'grid' | 'list') || 'grid'
  );
  const [darkTheme, setDarkTheme] = useState<boolean>(() => localStorage.getItem('dash_dark') === '1');
  const [rescanning, setRescanning] = useState(false);

  const [renameTarget, setRenameTarget] = useState<DashboardProject | null>(null);
  const [renameVal, setRenameVal] = useState('');
  const [metaTarget, setMetaTarget] = useState<DashboardProject | null>(null);
  const [tagsVal, setTagsVal] = useState('');
  const [notesVal, setNotesVal] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<DashboardProject | null>(null);
  const [deleteExports, setDeleteExports] = useState(false);

  useEffect(() => {
    localStorage.setItem('dash_tab', stateTab);
    localStorage.setItem('dash_search', search);
    localStorage.setItem('dash_sort', sortBy);
    localStorage.setItem('dash_view', viewMode);
    localStorage.setItem('dash_dark', darkTheme ? '1' : '0');
  }, [stateTab, search, sortBy, viewMode, darkTheme]);

  const loadData = async () => {
    const includeTrashed = stateTab === 'Trash';
    const stateParam = stateTab === 'All' || stateTab === 'Trash' ? '' : `&state=${encodeURIComponent(stateTab)}`;
    const [rList, rSum] = await Promise.all([
      fetch(
        `/api/projects?include_trashed=${includeTrashed}&sort_by=${encodeURIComponent(sortBy)}&search=${encodeURIComponent(search)}${stateParam}`
      ),
      fetch('/api/projects/summary'),
    ]);
    if (rList.ok) {
      const arr: DashboardProject[] = await rList.json();
      setProjects(includeTrashed ? arr.filter((p) => !!p.trashed_at) : arr);
    }
    if (rSum.ok) setSummary(await rSum.json());
  };

  useEffect(() => {
    loadData();
  }, [stateTab, search, sortBy]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    fetch(`/api/projects/${encodeURIComponent(selectedId)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setDetail(d))
      .catch(() => {});
  }, [selectedId, projects]);

  const allTags = useMemo(() => {
    const s = new Set<string>();
    for (const p of projects) for (const t of p.tags) s.add(t);
    return Array.from(s).sort();
  }, [projects]);

  const visibleProjects = useMemo(() => {
    const now = Date.now();
    return projects.filter((p) => {
      if (tagFilter !== 'all' && !p.tags.includes(tagFilter)) return false;
      if (dateRange !== 'all') {
        const ts = new Date(p.modified_at).getTime();
        const days = dateRange === '1d' ? 1 : dateRange === '7d' ? 7 : 30;
        if (now - ts > days * 86400 * 1000) return false;
      }
      return true;
    });
  }, [projects, tagFilter, dateRange]);

  const latestProject = useMemo(
    () => projects.find((p) => !p.trashed_at && p.state !== 'Missing') ?? null,
    [projects]
  );

  const revealPath = async (path: string, revealFolder = true) => {
    await fetch('/api/open-path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, reveal_folder: revealFolder }),
    });
  };

  const bgMain = darkTheme ? 'bg-slate-900 text-slate-100' : 'bg-slate-50 text-slate-900';
  const cardBg = darkTheme ? 'bg-slate-800 border-slate-700' : 'bg-white border-slate-200';
  const mutedTxt = darkTheme ? 'text-slate-400' : 'text-slate-500';

  return (
    <div data-testid="projects-dashboard" className={`flex-1 flex flex-col min-h-0 overflow-hidden ${bgMain}`}>
      {/* Top Hero & Summary Cards */}
      <div className={`px-6 py-4 border-b ${darkTheme ? 'border-slate-700 bg-slate-800/60' : 'border-slate-200 bg-white'}`}>
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h1 className="text-lg font-bold tracking-tight">Projects Dashboard</h1>
            <p className={`text-xs ${mutedTxt}`}>
              Manage .asmproj assembly projects, exports, and revisions
            </p>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            {latestProject && (
              <button
                type="button"
                onClick={() => onOpenProject(latestProject.file_path)}
                className="px-3 py-1.5 rounded bg-[#E4572E] hover:bg-[#cc4a23] text-white text-xs font-bold inline-flex items-center gap-1.5 shadow-sm"
              >
                Continue where you left off <ArrowRight size={13} />
              </button>
            )}
            <button
              type="button"
              onClick={async () => {
                setRescanning(true);
                await fetch('/api/projects/rescan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
                await loadData();
                setRescanning(false);
              }}
              className={`px-3 py-1.5 rounded border text-xs font-semibold inline-flex items-center gap-1.5 ${cardBg}`}
            >
              <RefreshCw size={13} className={rescanning ? 'animate-spin' : ''} />
              {rescanning ? 'Scanning...' : 'Rescan folders'}
            </button>
            <button
              type="button"
              onClick={onNewFromStep}
              className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold inline-flex items-center gap-1.5"
            >
              <Plus size={13} /> New Project from STEP
            </button>
            <button
              type="button"
              onClick={onOpenModal}
              className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white text-xs font-semibold inline-flex items-center gap-1.5"
            >
              <FolderOpen size={13} /> Open .asmproj
            </button>
            <label className="px-3 py-1.5 rounded bg-[#3F7CCB] text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer">
              <Upload size={13} /> Upload STEP
              <input
                type="file"
                accept=".step,.stp"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) onUploadStep(f);
                }}
              />
            </label>
            <button
              type="button"
              title="Toggle light/dark dashboard theme"
              onClick={() => setDarkTheme((d) => !d)}
              className={`p-1.5 rounded border ${cardBg}`}
            >
              {darkTheme ? <Sun size={14} /> : <Moon size={14} />}
            </button>
          </div>
        </div>

        {/* Summary Cards */}
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
          {[
            ['Projects', summary?.total_projects ?? projects.length],
            ['Edited Today', summary?.edited_today ?? 0],
            ['Needing Review', summary?.needing_review ?? 0],
            ['Exports', summary?.total_exports ?? 0],
            ['Storage Used', fmtBytes(summary?.storage_bytes ?? 0)],
          ].map(([label, val]) => (
            <div key={String(label)} className={`p-3 rounded-lg border ${cardBg}`}>
              <div className={`text-[11px] font-medium ${mutedTxt}`}>{label}</div>
              <div className="text-base font-bold mt-0.5">{val}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Filter Tabs & Toolbar */}
      <div className={`px-6 py-2.5 border-b flex flex-wrap items-center justify-between gap-2 ${darkTheme ? 'border-slate-700' : 'border-slate-200'}`}>
        <div className="flex items-center gap-1 flex-wrap">
          {STATE_TABS.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setStateTab(t)}
              className={`px-2.5 py-1 rounded text-xs font-semibold ${
                stateTab === t
                  ? 'bg-[#0B2A4A] text-white'
                  : darkTheme
                  ? 'text-slate-300 hover:bg-slate-800'
                  : 'text-slate-600 hover:bg-slate-200/70'
              }`}
            >
              {t}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 flex-wrap text-xs">
          <div className="relative">
            <Search size={13} className="absolute left-2.5 top-2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search name, tag, STEP, note..."
              className={`pl-7 pr-6 py-1 rounded border text-xs w-52 ${cardBg}`}
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch('')}
                className="absolute right-1.5 top-1.5 text-slate-400"
              >
                <X size={13} />
              </button>
            )}
          </div>

          <select
            value={dateRange}
            onChange={(e) => setDateRange(e.target.value)}
            className={`px-2 py-1 rounded border text-xs ${cardBg}`}
          >
            <option value="all">Any date</option>
            <option value="1d">Today</option>
            <option value="7d">Last 7 days</option>
            <option value="30d">Last 30 days</option>
          </select>

          <select
            value={tagFilter}
            onChange={(e) => setTagFilter(e.target.value)}
            className={`px-2 py-1 rounded border text-xs ${cardBg}`}
          >
            <option value="all">All tags</option>
            {allTags.map((t) => (
              <option key={t} value={t}>
                #{t}
              </option>
            ))}
          </select>

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            className={`px-2 py-1 rounded border text-xs ${cardBg}`}
          >
            <option value="modified_at">Sort: Last Edited</option>
            <option value="created_at">Sort: Created</option>
            <option value="name">Sort: Name A–Z</option>
            <option value="progress">Sort: Progress</option>
          </select>

          <div className={`flex rounded border overflow-hidden ${cardBg}`}>
            <button
              type="button"
              onClick={() => setViewMode('grid')}
              className={`p-1.5 ${viewMode === 'grid' ? 'bg-[#0B2A4A] text-white' : ''}`}
              title="Grid view"
            >
              <Grid size={13} />
            </button>
            <button
              type="button"
              onClick={() => setViewMode('list')}
              className={`p-1.5 ${viewMode === 'list' ? 'bg-[#0B2A4A] text-white' : ''}`}
              title="List view"
            >
              <List size={13} />
            </button>
          </div>
        </div>
      </div>

      {/* Main Content: Grid/List + Detail & Activity Sidebar */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        <div className="flex-1 overflow-y-auto p-6">
          {visibleProjects.length === 0 ? (
            <div className={`rounded-xl border border-dashed p-10 text-center space-y-3 ${cardBg}`}>
              <FileBox size={32} className="mx-auto text-slate-400" />
              <div className="text-sm font-bold">No projects found</div>
              <p className={`text-xs max-w-md mx-auto ${mutedTxt}`}>
                Upload a STEP assembly, load the sample model, or open an existing .asmproj file.
              </p>
              <div className="flex justify-center gap-2 pt-2">
                <button
                  type="button"
                  onClick={onLoadSample}
                  className="px-3 py-1.5 rounded bg-[#3F7CCB] text-white text-xs font-semibold"
                >
                  Load Sample STEP
                </button>
                <button
                  type="button"
                  onClick={onOpenModal}
                  className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white text-xs font-semibold"
                >
                  Open .asmproj
                </button>
              </div>
            </div>
          ) : viewMode === 'grid' ? (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {visibleProjects.map((p) => (
                <div
                  key={p.id}
                  data-testid={`dashboard-card-${p.name}`}
                  onClick={() => setSelectedId(p.id)}
                  className={`rounded-xl border p-3.5 space-y-2.5 cursor-pointer transition-shadow hover:shadow-md ${cardBg} ${
                    selectedId === p.id ? 'ring-2 ring-[#E4572E]' : ''
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-bold text-sm truncate">{p.name}</div>
                      <div className={`text-[11px] truncate ${mutedTxt}`}>
                        Created {fmtDate(p.created_at)} from {p.source_step_name}
                      </div>
                    </div>
                    <StateBadge state={p.state} />
                  </div>

                  <div className="flex items-center gap-3 text-[11px]">
                    <span>{p.step_count} steps</span>
                    <span>•</span>
                    <span>{p.part_count} parts</span>
                    <span>•</span>
                    <span>{p.save_count} saves</span>
                    {p.outdated_export && (
                      <span className="px-1.5 py-0.2 rounded bg-amber-100 text-amber-900 font-semibold text-[10px]">
                        Outdated export
                      </span>
                    )}
                  </div>

                  <div className="w-full h-1.5 rounded-full bg-slate-200 overflow-hidden">
                    <div
                      className="h-full bg-[#3F7CCB]"
                      style={{ width: `${Math.min(100, Math.max(0, p.sequenced_percent))}%` }}
                    />
                  </div>

                  <div className={`text-[11px] flex items-center justify-between ${mutedTxt}`}>
                    <span>Last edited {fmtDate(p.modified_at)}</span>
                    <span>Exported: {p.last_exported_at ? fmtDate(p.last_exported_at) : 'Never'}</span>
                  </div>

                  <div className="pt-1 flex flex-wrap gap-1.5">
                    {!p.trashed_at ? (
                      <>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenProject(p.file_path, false);
                          }}
                          className="px-2.5 py-1 rounded bg-[#0B2A4A] text-white text-[11px] font-semibold"
                        >
                          Open
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenProject(p.file_path, true);
                          }}
                          className={`px-2 py-1 rounded border text-[11px] ${cardBg}`}
                        >
                          Read-only
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setRenameTarget(p);
                            setRenameVal(p.name);
                          }}
                          className={`px-2 py-1 rounded border text-[11px] ${cardBg}`}
                        >
                          Rename
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setMetaTarget(p);
                            setTagsVal(p.tags.join(', '));
                            setNotesVal(p.notes);
                          }}
                          className={`px-2 py-1 rounded border text-[11px] ${cardBg}`}
                        >
                          <Tag size={11} />
                        </button>
                        <button
                          type="button"
                          onClick={async (e) => {
                            e.stopPropagation();
                            await fetch(`/api/projects/${encodeURIComponent(p.id)}/trash`, { method: 'POST' });
                            loadData();
                          }}
                          className="px-2 py-1 rounded border border-red-200 text-red-600 text-[11px]"
                          title="Move to trash"
                        >
                          <Trash2 size={11} />
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={async (e) => {
                            e.stopPropagation();
                            await fetch(`/api/projects/${encodeURIComponent(p.id)}/restore`, { method: 'POST' });
                            loadData();
                          }}
                          className="px-2.5 py-1 rounded bg-emerald-600 text-white text-[11px] font-semibold inline-flex items-center gap-1"
                        >
                          <RotateCcw size={11} /> Restore
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setDeleteTarget(p);
                            setDeleteExports(false);
                          }}
                          className="px-2.5 py-1 rounded bg-red-600 text-white text-[11px] font-semibold"
                        >
                          Delete permanently
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className={`rounded-xl border divide-y ${cardBg}`}>
              {visibleProjects.map((p) => (
                <div
                  key={p.id}
                  onClick={() => setSelectedId(p.id)}
                  className="px-4 py-2.5 flex items-center justify-between gap-3 cursor-pointer hover:bg-slate-100/50 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-bold truncate">{p.name}</span>
                      <StateBadge state={p.state} />
                      {p.outdated_export && (
                        <span className="px-1.5 rounded bg-amber-100 text-amber-900 text-[10px] font-semibold">
                          Outdated export
                        </span>
                      )}
                    </div>
                    <div className={`text-[11px] truncate ${mutedTxt}`}>
                      Created {fmtDate(p.created_at)} from {p.source_step_name} · Last edited{' '}
                      {fmtDate(p.modified_at)} ({p.save_count} saves)
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenProject(p.file_path);
                    }}
                    className="px-3 py-1 rounded bg-[#0B2A4A] text-white font-semibold"
                  >
                    Open
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Right Detail + Recent Activity Sidebar */}
        <aside className={`w-80 shrink-0 border-l overflow-y-auto p-4 space-y-4 text-xs ${darkTheme ? 'border-slate-700 bg-slate-800/40' : 'border-slate-200 bg-white'}`}>
          {detail ? (
            <div className="space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-bold text-sm">{detail.name}</div>
                  <div className={`text-[11px] ${mutedTxt}`}>{detail.source_step_name}</div>
                </div>
                <StateBadge state={detail.state} />
              </div>

              <div className={`p-2.5 rounded border space-y-1 text-[11px] ${cardBg}`}>
                <div>Steps: {detail.step_count} · Parts: {detail.part_count}</div>
                <div>Saves: {detail.save_count} · Unresolved: {detail.unresolved_count}</div>
                <div>Size: {fmtBytes(detail.file_size_bytes)}</div>
                {detail.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1 pt-1">
                    {detail.tags.map((t) => (
                      <span key={t} className="px-1.5 py-0.2 rounded bg-blue-50 text-blue-800 text-[10px]">
                        #{t}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={() => revealPath(detail.file_path, true)}
                  className={`px-2 py-1 rounded border text-[11px] inline-flex items-center gap-1 ${cardBg}`}
                >
                  <FolderSearch size={11} /> Show in folder
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    await fetch(`/api/projects/${encodeURIComponent(detail.id)}`, {
                      method: 'PATCH',
                      headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({ is_archived: !detail.is_archived }),
                    });
                    loadData();
                  }}
                  className={`px-2 py-1 rounded border text-[11px] inline-flex items-center gap-1 ${cardBg}`}
                >
                  <Archive size={11} /> {detail.is_archived ? 'Unarchive' : 'Archive'}
                </button>
              </div>

              <div>
                <div className="font-bold text-[11px] uppercase tracking-wide mb-1.5">
                  Export History ({detail.exports?.length ?? 0})
                </div>
                {!detail.exports || detail.exports.length === 0 ? (
                  <div className={`text-[11px] ${mutedTxt}`}>No exports yet.</div>
                ) : (
                  <div className="space-y-1.5">
                    {detail.exports.map((ex) => (
                      <div key={ex.id} className={`p-2 rounded border text-[11px] ${cardBg}`}>
                        <div className="flex items-center justify-between font-semibold">
                          <span>{ex.export_type.toUpperCase()}</span>
                          {ex.is_outdated && (
                            <span className="px-1 rounded bg-amber-100 text-amber-900 text-[10px]">
                              Outdated
                            </span>
                          )}
                        </div>
                        <div className={`text-[10px] ${mutedTxt}`}>{fmtDate(ex.exported_at)}</div>
                        <div className="flex gap-2 pt-1">
                          <button
                            type="button"
                            onClick={() => revealPath(ex.file_path, false)}
                            className="text-[#3F7CCB] hover:underline inline-flex items-center gap-0.5"
                          >
                            <ExternalLink size={10} /> Open
                          </button>
                          <button
                            type="button"
                            onClick={() => revealPath(ex.file_path, true)}
                            className="text-slate-500 hover:underline"
                          >
                            Folder
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <div className="font-bold text-[11px] uppercase tracking-wide mb-1.5">Change Log</div>
                <div className="space-y-1 max-h-36 overflow-y-auto">
                  {(detail.activities ?? []).map((ac) => (
                    <div key={ac.id} className={`text-[11px] flex justify-between gap-2 ${mutedTxt}`}>
                      <span className="truncate">
                        <strong className="uppercase">{ac.action}</strong> {ac.detail}
                      </span>
                      <span className="shrink-0 text-[10px]">{fmtDate(ac.created_at)}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <div className={`text-[11px] ${mutedTxt}`}>
              Select a project card to view export history, metadata, and change log.
            </div>
          )}

          <div className="pt-2 border-t border-slate-200">
            <div className="font-bold text-[11px] uppercase tracking-wide mb-2 flex items-center gap-1">
              <History size={12} /> Recent Activity
            </div>
            <div className="space-y-1.5">
              {(summary?.recent_activity ?? []).slice(0, 10).map((a) => (
                <div key={a.id} className={`text-[11px] ${mutedTxt}`}>
                  <span className="font-semibold text-slate-700">{a.project_name || 'Project'}</span>:{' '}
                  {a.action} ({fmtDate(a.created_at)})
                </div>
              ))}
            </div>
          </div>
        </aside>
      </div>

      {/* Rename Modal */}
      {renameTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white text-slate-900 rounded-xl shadow-xl p-4 w-full max-w-sm space-y-3 text-xs">
            <div className="font-bold text-sm">Rename Project</div>
            <input
              type="text"
              value={renameVal}
              onChange={(e) => setRenameVal(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
              autoFocus
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setRenameTarget(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  await fetch(`/api/projects/${encodeURIComponent(renameTarget.id)}`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: renameVal }),
                  });
                  setRenameTarget(null);
                  loadData();
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Save
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Tags / Notes Modal */}
      {metaTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white text-slate-900 rounded-xl shadow-xl p-4 w-full max-w-sm space-y-3 text-xs">
            <div className="font-bold text-sm">Edit Tags & Notes</div>
            <div>
              <label className="block font-semibold mb-1">Tags (comma-separated)</label>
              <input
                type="text"
                value={tagsVal}
                onChange={(e) => setTagsVal(e.target.value)}
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
              />
            </div>
            <div>
              <label className="block font-semibold mb-1">Notes</label>
              <textarea
                rows={3}
                value={notesVal}
                onChange={(e) => setNotesVal(e.target.value)}
                className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setMetaTarget(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  const tags = tagsVal.split(',').map((s) => s.trim()).filter(Boolean);
                  await fetch(`/api/projects/${encodeURIComponent(metaTarget.id)}`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ tags, notes: notesVal }),
                  });
                  setMetaTarget(null);
                  loadData();
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Save
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Permanent Delete Confirmation */}
      {deleteTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white text-slate-900 rounded-xl shadow-xl p-4 w-full max-w-md space-y-3 text-xs">
            <div className="font-bold text-sm text-red-700">Delete Permanently?</div>
            <p className="text-slate-600">
              This will permanently delete <span className="font-mono">{deleteTarget.file_path}</span>{' '}
              and its backup/lock files.
            </p>
            <label className="flex items-center gap-2 p-2 rounded bg-red-50 border border-red-200 cursor-pointer">
              <input
                type="checkbox"
                checked={deleteExports}
                onChange={(e) => setDeleteExports(e.target.checked)}
              />
              <span>Also delete exported PDF/PNG/HTML files linked to this project</span>
            </label>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  await fetch(
                    `/api/projects/${encodeURIComponent(deleteTarget.id)}?delete_exports=${deleteExports}`,
                    { method: 'DELETE' }
                  );
                  setDeleteTarget(null);
                  setSelectedId(null);
                  loadData();
                }}
                className="px-3 py-1.5 rounded bg-red-600 text-white font-semibold"
              >
                Delete Permanently
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
