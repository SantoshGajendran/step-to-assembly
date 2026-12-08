import React from 'react';
import { AlertTriangle, Check, Circle } from 'lucide-react';

export type WorkflowStage = 'orient' | 'sequence' | 'review' | 'export';

interface WorkflowProgressRailProps {
  activeStage: WorkflowStage;
  upAxisNeedsReview: boolean;
  hasSequence: boolean;
  sequenceReviewed: boolean;
  isValidating: boolean;
  onOrient: () => void;
  onSequence: () => void;
  onReview: () => void;
  onExport: () => void;
}

export const WorkflowProgressRail: React.FC<WorkflowProgressRailProps> = ({
  activeStage,
  upAxisNeedsReview,
  hasSequence,
  sequenceReviewed,
  isValidating,
  onOrient,
  onSequence,
  onReview,
  onExport,
}) => {
  const stages: Array<{
    id: WorkflowStage;
    label: string;
    complete: boolean;
    attention?: boolean;
    disabled?: boolean;
    onClick: () => void;
  }> = [
    { id: 'orient', label: 'Orient', complete: !upAxisNeedsReview, attention: upAxisNeedsReview, onClick: onOrient },
    { id: 'sequence', label: 'Sequence', complete: hasSequence, onClick: onSequence },
    {
      id: 'review',
      label: isValidating ? 'Validating...' : 'Review',
      complete: sequenceReviewed,
      disabled: !hasSequence || isValidating,
      onClick: onReview,
    },
    { id: 'export', label: 'Preview & Export', complete: false, onClick: onExport },
  ];

  const guidance: Record<WorkflowStage, string> = {
    orient: 'Set 4-way model Up-Axis (+Y/+Z/-Y/-Z) cleanly in 3D before authoring sequence.',
    sequence: 'Single sequence workbench: Edit steps, lock anchors, Pick 3D, or Auto-Record.',
    review: 'Validate physical support and swept clearance warnings before export.',
    export: '2D Vector PDF for print; U3D 3D PDF needs Acrobat Reader; 3D HTML works in any browser.',
  };

  return (
    <nav
      aria-label="Assembly workflow"
      className="min-h-9 px-4 py-1 bg-white border-b border-slate-200 flex items-center gap-1.5 shrink-0 overflow-x-auto"
    >
      <span className="mr-1 text-[9px] font-bold uppercase tracking-wider text-slate-400">Workflow</span>
      <button
        type="button"
        disabled
        aria-label="Upload complete"
        title="Model uploaded"
        className="h-7 px-2 rounded-md flex items-center gap-1 text-[11px] font-semibold text-emerald-800 bg-emerald-50 border border-emerald-200 disabled:opacity-100"
      >
        <Check size={12} />
        Upload
      </button>
      {stages.map((stage) => {
        const active = activeStage === stage.id;
        const Icon = stage.attention ? AlertTriangle : stage.complete ? Check : Circle;
        return (
          <button
            key={stage.id}
            type="button"
            onClick={stage.onClick}
            disabled={stage.disabled}
            aria-current={active ? 'step' : undefined}
            title={guidance[stage.id]}
            className={`h-7 px-2 rounded-md border flex items-center gap-1 text-[11px] font-semibold transition-colors disabled:opacity-45 disabled:cursor-not-allowed ${
              active
                ? 'bg-[#0B2A4A] border-[#0B2A4A] text-white'
                : stage.attention
                ? 'bg-amber-50 border-amber-200 text-amber-900 hover:bg-amber-100'
                : stage.complete
                ? 'bg-emerald-50 border-emerald-200 text-emerald-800 hover:bg-emerald-100'
                : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
            }`}
          >
            <Icon size={12} />
            {stage.label}
          </button>
        );
      })}
      <span className="ml-auto hidden xl:block text-[10px] text-slate-500 whitespace-nowrap">
        Hover a step for guidance
      </span>
    </nav>
  );
};
