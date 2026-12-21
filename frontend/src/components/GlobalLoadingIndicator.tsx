import React from 'react';

export interface GlobalLoadingTask {
  id: string;
  label: string;
  detail?: string;
  progress?: number;
  cancelJobId?: string;
}

interface GlobalLoadingIndicatorProps {
  tasks: GlobalLoadingTask[];
  onCancelJob?: (jobId: string) => void;
}

export const GlobalLoadingIndicator: React.FC<GlobalLoadingIndicatorProps> = ({ tasks, onCancelJob }) => {
  if (tasks.length === 0) return null;

  return (
    <div className="fixed inset-x-0 bottom-20 z-[60] flex justify-center px-4 pointer-events-none">
      <div
        data-testid="bottom-loading-toast"
        role="status"
        aria-live="polite"
        className="w-full max-w-[min(34rem,calc(100vw-2rem))] rounded-xl border border-[var(--color-border)] bg-white/95 p-3 shadow-2xl backdrop-blur-md pointer-events-auto"
      >
        <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-[var(--color-brand)]">
          <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-sky-100 border-t-[var(--color-accent)]" />
          <span>{tasks.length === 1 ? 'Working' : `${tasks.length} tasks in progress`}</span>
        </div>
        <div className="max-h-40 space-y-3 overflow-y-auto">
          {tasks.map((task) => {
            const progress =
              task.progress === undefined ? undefined : Math.max(0, Math.min(100, task.progress));
            return (
              <div key={task.id} className="space-y-1.5">
                <div className="flex items-center gap-3 text-xs">
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-semibold text-slate-800">{task.label}</div>
                    {task.detail && <div className="truncate text-[11px] text-slate-500">{task.detail}</div>}
                  </div>
                  {progress !== undefined && (
                    <span className="shrink-0 tabular-nums text-[11px] font-medium text-slate-500">
                      {Math.round(progress)}%
                    </span>
                  )}
                  {task.cancelJobId && onCancelJob && (
                    <button
                      type="button"
                      onClick={() => onCancelJob(task.cancelJobId!)}
                      className="shrink-0 rounded-md bg-rose-50 px-2 py-1 text-[11px] font-semibold text-rose-700 transition-colors hover:bg-rose-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-500"
                    >
                      Cancel
                    </button>
                  )}
                </div>
                <div
                  role="progressbar"
                  aria-label={`${task.label} progress`}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progress}
                  className="h-1.5 overflow-hidden rounded-full bg-slate-100"
                >
                  <div
                    className={`h-full rounded-full bg-[#3F7CCB] transition-[width] duration-300 ${
                      progress === undefined ? 'w-1/3 animate-pulse' : ''
                    }`}
                    style={progress === undefined ? undefined : { width: `${progress}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
