import React, { useState } from 'react';
import {
  AlertTriangle,
  FilePlus2,
  FolderOpen,
  RefreshCw,
  Save,
  Trash2,
  Upload,
  X,
} from 'lucide-react';

export interface RecentProjectItem {
  project_id: string;
  name: string;
  file_path: string;
  modified_at: string;
  source_filename: string;
  state?: string;
  missing?: boolean;
}

export const NewFromStepModal: React.FC<{
  defaultDir: string;
  onCreated: (openResponse: any) => void;
  onClose: () => void;
}> = ({ defaultDir, onCreated, onClose }) => {
  const [stepFile, setStepFile] = useState<File | null>(null);
  const [stepPath, setStepPath] = useState('');
  const [name, setName] = useState('');
  const [folder, setFolder] = useState(defaultDir);
  const [startMode, setStartMode] = useState<'auto' | 'empty'>('auto');
  const [embedStep, setEmbedStep] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const handleSubmit = async () => {
    if (!stepFile && !stepPath.trim()) {
      setErr('Choose a STEP file or enter a path.');
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const fd = new FormData();
      fd.append('name', name.trim() || stepFile?.name.replace(/\.(step|stp)$/i, '') || 'Untitled');
      fd.append('folder', folder);
      fd.append('start_mode', startMode);
      fd.append('embed_step', String(embedStep));
      if (stepFile) fd.append('file', stepFile);
      else fd.append('step_path', stepPath.trim());

      const res = await fetch('/api/asmproj/new-from-step', { method: 'POST', body: fd });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        setErr(d.detail || 'Failed to create project');
        setBusy(false);
        return;
      }
      const data = await res.json();
      onCreated(data);
    } catch (e: any) {
      setErr(String(e));
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
      <div className="bg-white rounded-xl shadow-xl border border-slate-200 w-full max-w-md overflow-hidden">
        <div className="px-4 py-3 bg-[#0B2A4A] text-white flex items-center justify-between">
          <span className="text-sm font-bold flex items-center gap-2">
            <FilePlus2 size={15} /> New Project from STEP
          </span>
          <button type="button" onClick={onClose} className="text-white/75 hover:text-white">
            <X size={16} />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs">
          <div>
            <label className="block font-semibold text-slate-700 mb-1">STEP File</label>
            <div className="flex gap-2">
              <input
                type="text"
                value={stepFile ? stepFile.name : stepPath}
                onChange={(e) => {
                  setStepFile(null);
                  setStepPath(e.target.value);
                }}
                placeholder="Choose a STEP file or paste path..."
                className="flex-1 px-2.5 py-1.5 border border-slate-300 rounded font-mono text-[11px]"
              />
              <label className="px-3 py-1.5 rounded border border-slate-300 bg-slate-50 hover:bg-slate-100 font-semibold cursor-pointer">
                Browse...
                <input
                  type="file"
                  accept=".step,.stp"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) {
                      setStepFile(f);
                      if (!name) setName(f.name.replace(/\.(step|stp)$/i, ''));
                    }
                  }}
                />
              </label>
            </div>
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">Project Name</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Assembly_Line_1"
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
            />
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">Folder</label>
            <input
              type="text"
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded font-mono text-[11px]"
            />
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">Start Mode</label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setStartMode('auto')}
                className={`p-2 rounded border text-left ${
                  startMode === 'auto'
                    ? 'border-[#0B2A4A] bg-blue-50 font-semibold text-[#0B2A4A]'
                    : 'border-slate-200 text-slate-600'
                }`}
              >
                Auto-generated sequence
              </button>
              <button
                type="button"
                onClick={() => setStartMode('empty')}
                className={`p-2 rounded border text-left ${
                  startMode === 'empty'
                    ? 'border-[#0B2A4A] bg-blue-50 font-semibold text-[#0B2A4A]'
                    : 'border-slate-200 text-slate-600'
                }`}
              >
                Empty sequence (manual)
              </button>
            </div>
          </div>

          <label className="flex items-center gap-2 p-2 rounded bg-slate-50 border border-slate-200 cursor-pointer">
            <input
              type="checkbox"
              checked={embedStep}
              onChange={(e) => setEmbedStep(e.target.checked)}
            />
            <span className="font-semibold text-slate-800">Embed STEP file in project</span>
          </label>

          {err && <div className="text-red-600 font-semibold">{err}</div>}
        </div>

        <div className="px-4 py-3 bg-slate-50 border-t border-slate-200 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded border border-slate-300 bg-white text-xs font-semibold text-slate-700"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={handleSubmit}
            className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white text-xs font-semibold hover:bg-[#133d68] disabled:opacity-50"
          >
            {busy ? 'Creating...' : 'Create Project'}
          </button>
        </div>
      </div>
    </div>
  );
};

export const SaveProjectModal: React.FC<{
  mode: 'save_as' | 'save_copy';
  defaultName: string;
  defaultDir: string;
  defaultEmbed: boolean;
  onConfirm: (opts: {
    name: string;
    targetPath: string;
    embedStep: boolean;
    description: string;
  }) => void;
  onClose: () => void;
}> = ({ mode, defaultName, defaultDir, defaultEmbed, onConfirm, onClose }) => {
  const [name, setName] = useState(defaultName);
  const [folder, setFolder] = useState(defaultDir);
  const [embedStep, setEmbedStep] = useState(defaultEmbed);
  const [description, setDescription] = useState('');

  const safeFile = (name || 'Untitled').replace(/[<>:"/\\|?*]/g, '_').trim();
  const fullPath = `${folder.replace(/[\\/]+$/, '')}\\${safeFile}.asmproj`;

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
      <div className="bg-white rounded-xl shadow-xl border border-slate-200 w-full max-w-md overflow-hidden">
        <div className="px-4 py-3 bg-[#0B2A4A] text-white flex items-center justify-between">
          <span className="text-sm font-bold flex items-center gap-2">
            <Save size={15} />
            {mode === 'save_copy' ? 'Save a Copy' : 'Save Project As'}
          </span>
          <button type="button" onClick={onClose} className="text-white/75 hover:text-white">
            <X size={16} />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs">
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Project Name</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded focus:outline-none focus:border-[#0B2A4A]"
              autoFocus
            />
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">Folder</label>
            <input
              type="text"
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded font-mono text-[11px]"
            />
            <div className="mt-1 text-[10px] text-slate-400 font-mono truncate">
              File: {fullPath}
            </div>
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">Description (optional)</label>
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Notes or revision summary"
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
            />
          </div>

          <label className="flex items-center gap-2 p-2 rounded bg-slate-50 border border-slate-200 cursor-pointer">
            <input
              type="checkbox"
              checked={embedStep}
              onChange={(e) => setEmbedStep(e.target.checked)}
            />
            <div>
              <div className="font-semibold text-slate-800">Embed STEP file in project</div>
              <div className="text-[10px] text-slate-500">
                Recommended for portability; uncheck for link-only mode.
              </div>
            </div>
          </label>
        </div>

        <div className="px-4 py-3 bg-slate-50 border-t border-slate-200 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded border border-slate-300 bg-white text-xs font-semibold text-slate-700"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => onConfirm({ name, targetPath: fullPath, embedStep, description })}
            className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white text-xs font-semibold hover:bg-[#133d68]"
          >
            {mode === 'save_copy' ? 'Save Copy' : 'Save Project'}
          </button>
        </div>
      </div>
    </div>
  );
};

export const OpenProjectModal: React.FC<{
  recentProjects: RecentProjectItem[];
  onOpenPath: (path: string, readOnly?: boolean) => void;
  onImportBundle: (file: File) => void;
  onRemoveFromList: (projectId: string) => void;
  onClose: () => void;
}> = ({ recentProjects, onOpenPath, onImportBundle, onRemoveFromList, onClose }) => {
  const [customPath, setCustomPath] = useState('');

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
      <div className="bg-white rounded-xl shadow-xl border border-slate-200 w-full max-w-xl overflow-hidden">
        <div className="px-4 py-3 bg-[#0B2A4A] text-white flex items-center justify-between">
          <span className="text-sm font-bold flex items-center gap-2">
            <FolderOpen size={15} /> Open Project (.asmproj)
          </span>
          <button type="button" onClick={onClose} className="text-white/75 hover:text-white">
            <X size={16} />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs">
          <div className="flex gap-2">
            <input
              type="text"
              value={customPath}
              onChange={(e) => setCustomPath(e.target.value)}
              placeholder="Paste path to .asmproj file..."
              className="flex-1 px-2.5 py-1.5 border border-slate-300 rounded font-mono text-[11px]"
            />
            <label className="px-3 py-1.5 rounded border border-slate-300 bg-slate-50 hover:bg-slate-100 font-semibold cursor-pointer">
              Browse...
              <input
                type="file"
                accept=".asmproj,.zip"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) onImportBundle(f);
                }}
              />
            </label>
            <button
              type="button"
              disabled={!customPath.trim()}
              onClick={() => onOpenPath(customPath.trim(), false)}
              className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold disabled:opacity-40"
            >
              Open
            </button>
          </div>

          <div className="flex items-center justify-between pt-1">
            <span className="font-bold text-slate-700 uppercase text-[10px] tracking-wide">
              Recent Projects ({recentProjects.length})
            </span>
            <label className="px-2.5 py-1 rounded border border-slate-300 bg-slate-50 hover:bg-slate-100 cursor-pointer inline-flex items-center gap-1 font-semibold text-slate-700">
              <Upload size={12} /> Import project bundle
              <input
                type="file"
                accept=".asmproj,.zip"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) onImportBundle(f);
                }}
              />
            </label>
          </div>

          <div className="max-h-60 overflow-y-auto border border-slate-200 rounded divide-y divide-slate-100">
            {recentProjects.length === 0 ? (
              <div className="p-4 text-center text-slate-400">No saved projects in index yet.</div>
            ) : (
              recentProjects.map((rp) => {
                const modDate = rp.modified_at ? new Date(rp.modified_at).toLocaleDateString() : '—';
                return (
                  <div
                    key={rp.project_id || rp.file_path}
                    className="px-3 py-2 flex items-center justify-between gap-2 hover:bg-slate-50"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="font-bold text-slate-800 truncate">{rp.name}</span>
                        <span
                          className={`px-1.5 py-0.2 rounded text-[10px] font-semibold ${
                            rp.missing
                              ? 'bg-red-100 text-red-700'
                              : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {rp.missing ? 'Missing' : rp.state || 'Saved'}
                        </span>
                      </div>
                      <div className="text-[10px] text-slate-500 truncate">
                        {rp.source_filename} · Modified {modDate}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      {!rp.missing && (
                        <>
                          <button
                            type="button"
                            onClick={() => onOpenPath(rp.file_path, false)}
                            className="px-2 py-1 rounded bg-[#0B2A4A] text-white text-[11px] font-semibold"
                          >
                            Open
                          </button>
                          <button
                            type="button"
                            onClick={() => onOpenPath(rp.file_path, true)}
                            className="px-2 py-1 rounded border border-slate-300 bg-white text-slate-700 text-[11px]"
                          >
                            Read-only
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        title="Remove from list"
                        onClick={() => onRemoveFromList(rp.project_id)}
                        className="p-1 rounded border border-slate-200 text-slate-500 hover:text-red-600 hover:border-red-200"
                      >
                        <Trash2 size={11} />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export const UnsavedPromptModal: React.FC<{
  projectName: string;
  onSave: () => void;
  onDontSave: () => void;
  onCancel: () => void;
}> = ({ projectName, onSave, onDontSave, onCancel }) => (
  <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
    <div className="bg-white rounded-xl shadow-xl border border-slate-200 w-full max-w-sm p-4 space-y-3">
      <div className="flex items-center gap-2 text-sm font-bold text-amber-800">
        <AlertTriangle size={16} className="text-amber-600" /> Unsaved Changes
      </div>
      <p className="text-xs text-slate-600">
        Save changes to <span className="font-semibold text-slate-900">{projectName}</span> before
        continuing?
      </p>
      <div className="flex justify-end gap-2 pt-1">
        <button
          type="button"
          onClick={onCancel}
          className="px-3 py-1.5 rounded border border-slate-300 text-xs font-semibold text-slate-700"
        >
          Cancel
        </button>
        <button
          type="button"
          onClick={onDontSave}
          className="px-3 py-1.5 rounded border border-red-300 text-xs font-semibold text-red-700 hover:bg-red-50"
        >
          Don&apos;t save
        </button>
        <button
          type="button"
          onClick={onSave}
          className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white text-xs font-semibold"
        >
          Save
        </button>
      </div>
    </div>
  </div>
);

export const RelinkStepModal: React.FC<{
  expectedFilename: string;
  hashMismatch?: { expected: string; actual: string; relinkedPath: string; diff: any } | null;
  onRelink: (path: string, treatAsUpdated: boolean) => void;
  onClose: () => void;
}> = ({ expectedFilename, hashMismatch, onRelink, onClose }) => {
  const [stepPath, setStepPath] = useState(hashMismatch?.relinkedPath ?? '');
  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
      <div className="bg-white rounded-xl shadow-xl border border-slate-200 w-full max-w-md p-4 space-y-3 text-xs">
        <div className="flex items-center justify-between">
          <span className="text-sm font-bold text-slate-800 flex items-center gap-1.5">
            <RefreshCw size={15} className="text-amber-600" />
            {hashMismatch ? 'STEP Model Changed' : 'Missing Source STEP File'}
          </span>
          <button type="button" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        {!hashMismatch ? (
          <p className="text-slate-600">
            Could not locate <span className="font-mono font-semibold">{expectedFilename}</span>.
            Enter its new path to relink:
          </p>
        ) : (
          <div className="p-2.5 rounded bg-amber-50 border border-amber-200 space-y-1">
            <div className="font-semibold text-amber-900">
              Hash differs from original model. Review changes:
            </div>
            <div>Matched parts: {hashMismatch.diff?.matched_count ?? 0}</div>
            <div>New parts: {(hashMismatch.diff?.new_parts ?? []).length}</div>
            <div>Removed parts: {(hashMismatch.diff?.removed_parts ?? []).length}</div>
          </div>
        )}

        <input
          type="text"
          value={stepPath}
          onChange={(e) => setStepPath(e.target.value)}
          placeholder="Path to .STEP file..."
          className="w-full px-2.5 py-1.5 border border-slate-300 rounded font-mono text-[11px]"
        />

        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded border border-slate-300 text-slate-700 font-semibold"
          >
            Cancel
          </button>
          {hashMismatch ? (
            <button
              type="button"
              onClick={() => onRelink(stepPath, true)}
              className="px-3 py-1.5 rounded bg-amber-600 text-white font-semibold"
            >
              Treat as updated model
            </button>
          ) : (
            <button
              type="button"
              disabled={!stepPath.trim()}
              onClick={() => onRelink(stepPath.trim(), false)}
              className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold disabled:opacity-40"
            >
              Relink STEP file
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
